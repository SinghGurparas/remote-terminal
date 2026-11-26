import asyncio
import contextlib
import getpass
import json
import logging
import signal
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

from aiohttp import WSMsgType, web

from . import PROTOCOL_VERSION
from .auth.pam import PamAuthenticator
from .auth.rate_limiter import RateLimiter
from .auth.session import SessionManager
from .auth.tokens import OneTimeToken, PreauthStore
from .auth.totp import TotpVerifier, load_or_create_secret
from .config import Config, validate
from .errors import (
    AuthError,
    InhibitError,
    InvalidTokenError,
    MalformedRequestError,
    OriginForbiddenError,
    PayloadTooLargeError,
    PreauthRequiredError,
    PtySpawnError,
    RateLimitedError,
    RemoteTerminalError,
    SessionActiveError,
    UnauthenticatedError,
    UnsupportedMediaTypeError,
)
from .inhibit.base import RefCountedInhibitor, create_inhibitor
from .logging_setup import correlation_id, log_event, new_correlation_id
from .security import (
    check_origin,
    clear_cookie,
    client_ip,
    origin_of,
    require_https,
    security_headers_middleware,
    set_cookie,
)
from .terminal.pty_session import PtySession
from .tunnel.base import AsyncioCommandRunner, create_tunnel

LOGGER = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
HEALTH_PATH = "/v1/health"
WS_SUBPROTOCOL = "rt.v1"
JSON_CONTENT_TYPE = "application/json"
GENERIC_INTERNAL_MESSAGE = "internal error"
WS_CLOSE_NORMAL = 1000
WS_CLOSE_GOING_AWAY = 1001
WS_CLOSE_POLICY = 1008
WS_CLOSE_INTERNAL = 1011
MS_PER_SECOND = 1000.0

ALLOWED_ORIGINS_KEY = web.AppKey("allowed_origins", set)
CONFIG_KEY = web.AppKey("config", Config)

PtyFactory = Callable[..., Awaitable[PtySession]]


def resolve_web_root(cfg: Config) -> Path:
    return (PROJECT_ROOT / cfg.server.web_root).resolve()


def _error_response(exc: RemoteTerminalError) -> web.Response:
    body: dict = {"error": exc.code, "message": exc.message}
    headers = {}
    if isinstance(exc, RateLimitedError):
        body["retry_after_s"] = round(exc.retry_after_s, 3)
        headers["Retry-After"] = str(max(1, int(exc.retry_after_s + 0.999)))
    return web.json_response(body, status=exc.http_status, headers=headers)


@web.middleware
async def request_context_middleware(request: web.Request, handler):
    correlation_id.set(new_correlation_id())
    try:
        if request.path != HEALTH_PATH:
            require_https(request, request.app[CONFIG_KEY].server.require_forwarded_https)
        return await handler(request)
    except RemoteTerminalError as exc:
        log_event(
            LOGGER, logging.WARNING, "http.error",
            status=exc.http_status, code=exc.code, path=request.path,
        )
        return _error_response(exc)
    except web.HTTPRequestEntityTooLarge:
        return _error_response(PayloadTooLargeError("request body too large"))
    except web.HTTPException:
        raise
    except Exception as exc:
        log_event(
            LOGGER, logging.ERROR, "http.error",
            status=500, code=type(exc).__name__, path=request.path,
        )
        return _error_response(RemoteTerminalError(GENERIC_INTERNAL_MESSAGE))


class TerminalHandlers:
    def __init__(
        self,
        cfg: Config,
        *,
        username: str,
        authenticator,
        limiter: RateLimiter,
        tokens: OneTimeToken,
        preauth: PreauthStore,
        totp: TotpVerifier | None,
        sessions: SessionManager,
        inhibitor: RefCountedInhibitor,
        pty_factory: PtyFactory,
        clock: Callable[[], float],
        allowed_origins: set,
        ip_header: str,
    ):
        self.cfg = cfg
        self.ip_header = ip_header
        self.username = username
        self.authenticator = authenticator
        self.limiter = limiter
        self.tokens = tokens
        self.preauth = preauth
        self.totp = totp
        self.sessions = sessions
        self.inhibitor = inhibitor
        self.pty_factory = pty_factory
        self.clock = clock
        self.allowed_origins = allowed_origins
        self.web_root = resolve_web_root(cfg)
        self.active_ws: web.WebSocketResponse | None = None
        self.active_pty: PtySession | None = None
        self.output_backlog: bytearray = bytearray()
        self.output_pump_task: asyncio.Task | None = None
        self.pty_inhibited: bool = False

    def _client_ip(self, request: web.Request) -> str:
        return client_ip(request, self.ip_header)

    def _guard_post(self, request: web.Request) -> None:
        check_origin(request, self.allowed_origins)
        if request.content_type != JSON_CONTENT_TYPE:
            raise UnsupportedMediaTypeError("content type must be application/json")

    async def _json_body(self, request: web.Request) -> dict:
        self._guard_post(request)
        try:
            body = await request.json()
        except web.HTTPRequestEntityTooLarge:
            raise
        except ValueError as exc:
            raise MalformedRequestError("body must be valid JSON") from exc
        if not isinstance(body, dict):
            raise MalformedRequestError("body must be a JSON object")
        return body

    def _padded(self, handler):
        floor_s = self.cfg.auth.min_response_ms / MS_PER_SECOND

        async def wrapper(request: web.Request):
            loop = asyncio.get_running_loop()
            started = loop.time()
            try:
                return await handler(request)
            finally:
                remaining = floor_s - (loop.time() - started)
                if remaining > 0:
                    await asyncio.sleep(remaining)

        return wrapper

    def _enforce_limit(self, ip: str, outcome_event: str) -> None:
        decision = self.limiter.check(ip)
        if not decision.allowed:
            log_event(LOGGER, logging.WARNING, outcome_event, outcome="rate_limited", client_ip=ip)
            raise RateLimitedError(decision.retry_after_s, "too many attempts")

    def _record_failure(self, ip: str) -> None:
        decision = self.limiter.record_failure(ip)
        if not decision.allowed:
            log_event(
                LOGGER, logging.WARNING, "auth.ratelimit.lockout",
                client_ip=ip, retry_after_s=round(decision.retry_after_s, 3),
            )

    async def index(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(self.web_root / "index.html")

    async def static_asset(self, request: web.Request) -> web.StreamResponse:
        candidate = (self.web_root / request.match_info["path"]).resolve()
        if not candidate.is_relative_to(self.web_root) or not candidate.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(candidate)

    async def health(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "protocol": PROTOCOL_VERSION})

    async def auth_token(self, request: web.Request) -> web.Response:
        ip = self._client_ip(request)
        self._enforce_limit(ip, "auth.token.exchange")
        body = await self._json_body(request)
        token = body.get("token")
        if not isinstance(token, str) or not 0 < len(token) <= self.cfg.auth.max_token_length:
            raise MalformedRequestError("token must be a non-empty string")
        if not self.tokens.consume(token):
            self._record_failure(ip)
            log_event(LOGGER, logging.WARNING, "auth.token.exchange", outcome="invalid", client_ip=ip)
            raise InvalidTokenError("invalid token")
        response = web.json_response(
            {"username": self.username, "totp_required": self.cfg.totp_required()}
        )
        set_cookie(
            response, self.cfg.session.preauth_cookie_name,
            self.preauth.issue(), int(self.cfg.auth.preauth_ttl_s),
        )
        log_event(LOGGER, logging.INFO, "auth.token.exchange", outcome="ok", client_ip=ip)
        return response

    def _parse_credentials(self, body: dict) -> tuple[str, str]:
        password = body.get("password")
        limit = self.cfg.auth.max_password_length
        if not isinstance(password, str) or not 0 < len(password) <= limit:
            raise MalformedRequestError("password must be a non-empty string")
        code = body.get("totp", "")
        if self.cfg.totp_required() and not isinstance(code, str):
            raise MalformedRequestError("totp must be a string")
        return password, code if isinstance(code, str) else ""

    async def _verify_credentials(self, password: str, code: str) -> str | None:
        """Returns a failure outcome label, or None when both factors pass."""
        if not await self.authenticator.authenticate_async(self.username, password):
            return "bad_password"
        if self.totp is not None and not self.totp.verify(code):
            return "bad_totp"
        return None

    async def auth_login(self, request: web.Request) -> web.Response:
        ip = self._client_ip(request)
        self._enforce_limit(ip, "auth.login")
        body = await self._json_body(request)
        pre_cookie = request.cookies.get(self.cfg.session.preauth_cookie_name)
        if not self.preauth.validate(pre_cookie):
            log_event(LOGGER, logging.WARNING, "auth.login", outcome="preauth_missing", client_ip=ip)
            raise PreauthRequiredError("complete the URL token exchange first")
        password, code = self._parse_credentials(body)
        if self.sessions.has_active():
            log_event(LOGGER, logging.WARNING, "auth.login", outcome="session_active", client_ip=ip)
            raise SessionActiveError("a session is already active")
        failure = await self._verify_credentials(password, code)
        if failure is not None:
            self._record_failure(ip)
            log_event(
                LOGGER, logging.WARNING, "auth.login",
                outcome=failure, client_ip=ip, username=self.username,
            )
            raise AuthError("invalid credentials")
        self.limiter.record_success(ip)
        session_cookie, session = self.sessions.create(ip)
        self.preauth.revoke(pre_cookie)
        session_cfg = self.cfg.session
        response = web.json_response(
            {
                "username": self.username,
                "idle_timeout_s": int(session_cfg.idle_timeout_s),
                "absolute_timeout_s": int(session_cfg.absolute_timeout_s),
            }
        )
        set_cookie(response, session_cfg.cookie_name, session_cookie, int(session_cfg.absolute_timeout_s))
        clear_cookie(response, session_cfg.preauth_cookie_name)
        log_event(LOGGER, logging.INFO, "auth.login", outcome="ok", client_ip=ip, username=self.username)
        log_event(LOGGER, logging.INFO, "session.created", session_id_prefix=session.id_hash[:8])
        return response

    def _require_session(self, request: web.Request) -> str:
        cookie = request.cookies.get(self.cfg.session.cookie_name)
        if self.sessions.validate(cookie) is None:
            raise UnauthenticatedError("authentication required")
        return cookie

    async def auth_logout(self, request: web.Request) -> web.Response:
        check_origin(request, self.allowed_origins)
        cookie = self._require_session(request)
        self.sessions.destroy(cookie)
        await self._teardown_pty()
        if self.active_ws is not None and not self.active_ws.closed:
            await self.active_ws.close(code=WS_CLOSE_NORMAL)
        response = web.Response(status=204)
        clear_cookie(response, self.cfg.session.cookie_name)
        log_event(LOGGER, logging.INFO, "auth.logout")
        return response

    async def session_info(self, request: web.Request) -> web.Response:
        cookie = self._require_session(request)
        session = self.sessions.validate(cookie)
        now = self.clock()
        cfg = self.cfg.session
        return web.json_response(
            {
                "username": self.username,
                "expires_in_s": max(0, int(cfg.absolute_timeout_s - (now - session.created_at))),
                "idle_remaining_s": max(0, int(cfg.idle_timeout_s - (now - session.last_activity))),
            }
        )

    async def _teardown_pty(self) -> None:
        pty = self.active_pty
        self.active_pty = None
        if self.output_pump_task is not None and not self.output_pump_task.done():
            task = self.output_pump_task
            self.output_pump_task = None
            if task is not asyncio.current_task():
                task.cancel()
        if pty is not None:
            await pty.close()
        if self.pty_inhibited:
            self.pty_inhibited = False
            await self.inhibitor.release()
        self.output_backlog.clear()

    async def _pump_pty_output(self, pty: PtySession) -> None:
        try:
            async for chunk in pty.output():
                self.output_backlog.extend(chunk)
                max_backlog = self.cfg.session.backlog_bytes
                if len(self.output_backlog) > max_backlog:
                    del self.output_backlog[:-max_backlog]
                ws = self.active_ws
                if ws is not None and not ws.closed:
                    try:
                        await ws.send_bytes(chunk)
                    except Exception:
                        pass
            code, signal_number = await pty.wait_exit()
            ws = self.active_ws
            if ws is not None and not ws.closed:
                try:
                    await ws.send_json({"type": "exit", "code": code, "signal": signal_number})
                except Exception:
                    pass
        finally:
            await self._teardown_pty()

    async def ws_terminal(self, request: web.Request) -> web.StreamResponse:
        try:
            check_origin(request, self.allowed_origins)
        except OriginForbiddenError:
            log_event(
                LOGGER, logging.WARNING, "ws.reject", reason="origin",
                client_ip=self._client_ip(request), origin=request.headers.get("Origin", ""),
            )
            raise
        cookie = self._require_session(request)
        ws = web.WebSocketResponse(
            protocols=(WS_SUBPROTOCOL,),
            heartbeat=self.cfg.session.ws_heartbeat_s,
            max_msg_size=self.cfg.server.max_ws_message_bytes,
        )
        if not ws.can_prepare(request).ok:
            return web.json_response(
                {"error": "upgrade_required", "message": "websocket upgrade required"}, status=426
            )
        if self.active_ws is not None and not self.active_ws.closed:
            log_event(LOGGER, logging.INFO, "ws.replace_active")
            await self.active_ws.close(code=WS_CLOSE_GOING_AWAY)
        self.active_ws = ws
        started = self.clock()
        close_code, close_reason = WS_CLOSE_NORMAL, ""
        try:
            await ws.prepare(request)
            log_event(LOGGER, logging.INFO, "ws.open")
            if self.active_pty is None:
                pty = await self._open_terminal(ws)
                if pty is None:
                    close_code = WS_CLOSE_INTERNAL
                    return ws
                self.active_pty = pty
                if await self._acquire_inhibit():
                    self.pty_inhibited = True
                self.output_pump_task = asyncio.create_task(self._pump_pty_output(pty))
            else:
                log_event(LOGGER, logging.INFO, "ws.reattach")
                terminal_cfg = self.cfg.terminal
                await ws.send_json(
                    {
                        "type": "ready",
                        "protocol": PROTOCOL_VERSION,
                        "cols": terminal_cfg.default_cols,
                        "rows": terminal_cfg.default_rows,
                        "reattach": True,
                    }
                )
                if self.output_backlog:
                    await ws.send_bytes(bytes(self.output_backlog))

            close_code, close_reason = await self._run_terminal(ws, self.active_pty, cookie)
        finally:
            if self.active_ws is ws:
                self.active_ws = None
            if not ws.closed:
                await ws.close(code=close_code, message=close_reason.encode("utf-8"))
            log_event(
                LOGGER, logging.INFO, "ws.close",
                code=close_code, reason=close_reason, duration_s=round(self.clock() - started, 3),
            )
        return ws

    async def close_active_ws(self, _app: web.Application) -> None:
        if self.active_ws is not None and not self.active_ws.closed:
            await self.active_ws.close(code=WS_CLOSE_GOING_AWAY)
        await self._teardown_pty()

    async def _open_terminal(self, ws: web.WebSocketResponse) -> PtySession | None:
        terminal_cfg = self.cfg.terminal
        try:
            pty = await self.pty_factory(terminal_cfg, terminal_cfg.default_cols, terminal_cfg.default_rows)
        except PtySpawnError as exc:
            await ws.send_json({"type": "error", "code": exc.code, "message": exc.message})
            return None
        await ws.send_json(
            {
                "type": "ready",
                "protocol": PROTOCOL_VERSION,
                "cols": terminal_cfg.default_cols,
                "rows": terminal_cfg.default_rows,
            }
        )
        return pty

    async def _acquire_inhibit(self) -> bool:
        try:
            await self.inhibitor.acquire()
        except InhibitError:
            return False
        return True

    async def _run_terminal(
        self, ws: web.WebSocketResponse, pty: PtySession, cookie: str
    ) -> tuple[int, str]:
        tasks = {
            asyncio.create_task(self._pump_input(ws, pty, cookie)): "input",
            asyncio.create_task(self._watch_expiry(cookie)): "expiry",
        }
        if self.output_pump_task is not None and not self.output_pump_task.done():
            tasks[self.output_pump_task] = "output"
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                if task is not self.output_pump_task:
                    task.cancel()
            await asyncio.gather(
                *(t for t in tasks if t is not self.output_pump_task), return_exceptions=True
            )
        finished = next(iter(done))
        kind = tasks[finished]
        if kind == "expiry":
            reason = finished.result() if not finished.exception() else "session_expired"
            await self._teardown_pty()
            self.sessions.destroy(cookie)
            return WS_CLOSE_POLICY, "idle_timeout" if reason == "idle" else "session_expired"
        if kind == "output":
            await self._teardown_pty()
            self.sessions.destroy(cookie)
            return WS_CLOSE_NORMAL, ""
        if finished.exception() is not None:
            return WS_CLOSE_INTERNAL, "internal_error"
        return finished.result() or (WS_CLOSE_NORMAL, "")

    async def _pump_output(self, ws: web.WebSocketResponse, pty: PtySession) -> tuple[int, str]:
        async for chunk in pty.output():
            await ws.send_bytes(chunk)
        code, signal_number = await pty.wait_exit()
        await ws.send_json({"type": "exit", "code": code, "signal": signal_number})
        return WS_CLOSE_NORMAL, ""

    async def _pump_input(
        self, ws: web.WebSocketResponse, pty: PtySession, cookie: str
    ) -> tuple[int, str] | None:
        async for message in ws:
            if message.type == WSMsgType.BINARY:
                try:
                    pty.write(message.data)
                except BufferError:
                    return 1009, "input_overflow"
                self.sessions.touch(cookie)
            elif message.type == WSMsgType.TEXT:
                await self._handle_control(ws, pty, cookie, message.data)
        return None

    async def _handle_control(
        self, ws: web.WebSocketResponse, pty: PtySession, cookie: str, raw: str
    ) -> None:
        try:
            control = json.loads(raw)
            kind = control["type"]
            if kind == "ping":
                await ws.send_json({"type": "pong"})
                return
            if kind == "resize":
                cols, rows = control["cols"], control["rows"]
                if isinstance(cols, bool) or isinstance(rows, bool):
                    raise TypeError
                pty.resize(int(cols), int(rows))
                self.sessions.touch(cookie)
                return
            raise KeyError(kind)
        except (ValueError, KeyError, TypeError):
            await ws.send_json(
                {"type": "error", "code": "invalid_message", "message": "unsupported control message"}
            )

    async def _watch_expiry(self, cookie: str) -> tuple[int, str]:
        while True:
            await asyncio.sleep(self.cfg.session.watchdog_interval_s)
            reason = self.sessions.expiry_reason(cookie)
            if reason is not None:
                log_event(LOGGER, logging.INFO, "session.expired", reason=reason)
                return WS_CLOSE_POLICY, "idle_timeout" if reason == "idle" else "session_expired"


def create_app(
    cfg: Config,
    *,
    username: str,
    authenticator,
    limiter: RateLimiter,
    tokens: OneTimeToken,
    preauth: PreauthStore,
    totp: TotpVerifier | None,
    sessions: SessionManager,
    inhibitor: RefCountedInhibitor,
    pty_factory: PtyFactory,
    clock: Callable[[], float],
    client_ip_header: str | None = None,
) -> web.Application:
    validate(cfg)
    app = web.Application(
        middlewares=[security_headers_middleware, request_context_middleware],
        client_max_size=cfg.server.max_request_body_bytes,
    )
    allowed_origins = set(cfg.server.allowed_origins)
    app[CONFIG_KEY] = cfg
    app[ALLOWED_ORIGINS_KEY] = allowed_origins
    handlers = TerminalHandlers(
        cfg,
        username=username,
        authenticator=authenticator,
        limiter=limiter,
        tokens=tokens,
        preauth=preauth,
        totp=totp,
        sessions=sessions,
        inhibitor=inhibitor,
        pty_factory=pty_factory,
        clock=clock,
        allowed_origins=allowed_origins,
        ip_header=client_ip_header or cfg.server.client_ip_header,
    )
    app.router.add_get("/", handlers.index)
    app.router.add_get("/static/{path:.*}", handlers.static_asset)
    app.router.add_get(HEALTH_PATH, handlers.health)
    app.router.add_post("/v1/auth/token", handlers._padded(handlers.auth_token))
    app.router.add_post("/v1/auth/login", handlers._padded(handlers.auth_login))
    app.router.add_post("/v1/auth/logout", handlers.auth_logout)
    app.router.add_get("/v1/session", handlers.session_info)
    app.router.add_get("/v1/ws", handlers.ws_terminal)
    app.on_shutdown.append(handlers.close_active_ws)
    return app


async def run_server(cfg: Config) -> None:
    username = getpass.getuser()
    clock = asyncio.get_running_loop().time
    state_dir = cfg.state_dir()
    totp = None
    if cfg.totp_required():
        auth = cfg.auth
        totp = TotpVerifier(
            load_or_create_secret(state_dir), auth.totp_digits, auth.totp_period_s, auth.totp_skew_steps
        )
    tokens = OneTimeToken(cfg.auth.url_token_bytes, cfg.auth.url_token_ttl_s)
    tunnel = create_tunnel(cfg.tunnel, AsyncioCommandRunner(), cfg.server.client_ip_header)
    inhibitor = create_inhibitor(cfg.inhibit)
    app = create_app(
        cfg,
        username=username,
        authenticator=PamAuthenticator(cfg.auth.pam_service),
        limiter=RateLimiter(cfg.auth.rate_limit),
        tokens=tokens,
        preauth=PreauthStore(cfg.auth.preauth_ttl_s, cfg.auth.url_token_bytes),
        totp=totp,
        sessions=SessionManager(cfg.session),
        inhibitor=inhibitor,
        pty_factory=lambda terminal_cfg, cols, rows: PtySession.spawn(
            terminal_cfg, cols, rows, username
        ),
        clock=clock,
        client_ip_header=tunnel.client_ip_header() if tunnel else None,
    )
    runner = web.AppRunner(app, shutdown_timeout=cfg.server.shutdown_grace_s)
    await runner.setup()
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)
    try:
        await web.TCPSite(runner, cfg.server.bind_host, cfg.server.port).start()
        local_url = f"http://127.0.0.1:{cfg.server.port}/"
        public_url = await tunnel.start(cfg.server.port) if tunnel else local_url
        app[ALLOWED_ORIGINS_KEY].add(origin_of(public_url))
        log_event(
            LOGGER, logging.INFO, "server.start",
            bind_host=cfg.server.bind_host, port=cfg.server.port,
            provider=cfg.tunnel.provider, totp_required=cfg.totp_required(),
        )
        log_event(LOGGER, logging.INFO, "auth.token.issued", ttl_s=cfg.auth.url_token_ttl_s)
        # The one-time URL is printed to stdout only; it must never reach the log stream.
        sys.stdout.write(f"{public_url}#t={tokens.issue()}\n")
        sys.stdout.flush()
        await stop_event.wait()
    finally:
        if tunnel:
            with contextlib.suppress(RemoteTerminalError):
                await tunnel.stop()
        await runner.cleanup()
        log_event(LOGGER, logging.INFO, "server.stop", reason="signal")
