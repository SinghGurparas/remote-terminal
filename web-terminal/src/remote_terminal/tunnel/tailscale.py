import json
import logging
import re
from urllib.parse import urlparse

from ..config import TailscaleConfig
from ..errors import TunnelStartError
from ..logging_setup import log_event
from .base import LOOPBACK_URL_TEMPLATE, CommandRunner, CommandTimeoutError, sanitize_output

LOGGER = logging.getLogger(__name__)
RUNNING_STATE = "Running"
TAILSCALE_LOGIN_HOST = "login.tailscale.com"
ENABLE_HTTPS_ADMIN_URL = f"https://{TAILSCALE_LOGIN_HOST}/admin/dns"
LOGIN_URL_PATTERN = re.compile(r"https://login\.tailscale\.com/[^\s\"'<>]+")
LOGIN_URL_TRAILING_PUNCTUATION = ".,);]"
HEALTH_SEPARATOR = "; "
STATE_STOPPED = "Stopped"
STATE_REMEDIATION = {
    "NeedsLogin": "tailscale is not logged in (state={state}); run `tailscale up`{login}",
    "NeedsMachineAuth": (
        "this machine is awaiting approval on the tailnet (state={state}); "
        "ask a tailnet admin to approve it"
    ),
    STATE_STOPPED: (
        "tailscale is stopped (state={state}); start the Tailscale app or run `tailscale up`"
    ),
}
DEFAULT_STATE_MESSAGE = "tailscale is not running (state={state})"
MAGICDNS_DISABLED_MESSAGE = (
    f"MagicDNS is disabled on the tailnet; enable it at {ENABLE_HTTPS_ADMIN_URL}"
)
HTTPS_DISABLED_MESSAGE = (
    f"HTTPS certificates are not enabled on this tailnet; enable them at "
    f"{ENABLE_HTTPS_ADMIN_URL} (DNS > HTTPS Certificates), then restart remote-terminal"
)


def _extract_login_url(text: str) -> str | None:
    match = LOGIN_URL_PATTERN.search(sanitize_output(text))
    if match is None:
        return None
    url = match.group(0).rstrip(LOGIN_URL_TRAILING_PUNCTUATION)
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != TAILSCALE_LOGIN_HOST:
        return None
    if parsed.username or parsed.password or parsed.port:
        return None
    return url


class TailscaleProvider:
    name = "tailscale"

    def __init__(self, cfg: TailscaleConfig, runner: CommandRunner, ip_header: str):
        self._cfg = cfg
        self._runner = runner
        self._ip_header = ip_header

    def client_ip_header(self) -> str:
        return self._ip_header

    async def _check_preconditions(self) -> str:
        result = await self._runner.run(
            [self._cfg.binary, "status", "--json"], self._cfg.command_timeout_s
        )
        if result.returncode != 0:
            raise TunnelStartError("tailscale status failed")
        try:
            status = json.loads(result.stdout)
            state = status["BackendState"]
            dns_name = status["Self"]["DNSName"]
        except (ValueError, KeyError, TypeError) as exc:
            raise TunnelStartError("unexpected tailscale status output") from exc
        health = status.get("Health") or []
        if state != RUNNING_STATE:
            login_url = _extract_login_url(str(status.get("AuthURL") or ""))
            login = f" or open {login_url}" if login_url else ""
            message = STATE_REMEDIATION.get(state, DEFAULT_STATE_MESSAGE).format(
                state=state, login=login
            )
            health_text = HEALTH_SEPARATOR.join(sanitize_output(str(item)) for item in health)
            raise TunnelStartError(f"{message}; {health_text}" if health_text else message)
        if not dns_name:
            raise TunnelStartError(MAGICDNS_DISABLED_MESSAGE)
        cert_domains = status.get("CertDomains") or []
        if not cert_domains:
            raise TunnelStartError(HTTPS_DISABLED_MESSAGE)
        return str(cert_domains[0]).rstrip(".")

    async def _existing_serve_proxy(self, host: str) -> tuple[bool, str | None]:
        """Returns (port_in_use, proxy_target) from `serve status`; best effort."""
        result = await self._runner.run(
            [self._cfg.binary, "serve", "status", "--json"], self._cfg.command_timeout_s
        )
        if result.returncode != 0:
            return False, None
        try:
            config = json.loads(result.stdout)
            port = str(self._cfg.https_port)
            web_entry = (config.get("Web") or {}).get(f"{host}:{port}")
            port_in_use = web_entry is not None or port in (config.get("TCP") or {})
            handler = ((web_entry or {}).get("Handlers") or {}).get("/") or {}
            return port_in_use, handler.get("Proxy")
        except (ValueError, AttributeError, TypeError):
            return False, None

    async def start(self, local_port: int) -> str:
        host = await self._check_preconditions()
        port = self._cfg.https_port
        target = LOOPBACK_URL_TEMPLATE.format(port=local_port)
        url = f"https://{host}:{port}/"
        port_in_use, existing_target = await self._existing_serve_proxy(host)
        if port_in_use:
            if existing_target != target:
                raise TunnelStartError(
                    f"tailscale serve already uses port {port} for a different target; "
                    f"run `tailscale serve --https={port} off` or change "
                    "tunnel.tailscale.https_port"
                )
            self._log_start(port, reused=True)
            return url
        try:
            result = await self._runner.run(
                [self._cfg.binary, "serve", "--bg", f"--https={port}", target],
                self._cfg.command_timeout_s,
            )
        except CommandTimeoutError as exc:
            login_url = _extract_login_url(f"{exc.stdout}\n{exc.stderr}")
            self._log_start_failed(port, login_url_found=login_url is not None)
            if login_url:
                raise TunnelStartError(
                    f"tailscale serve timed out after {exc.timeout_s:g}s waiting for interactive "
                    f"approval; open {login_url} to enable HTTPS/Serve on the tailnet, "
                    "then restart"
                ) from exc
            raise TunnelStartError(
                f"tailscale serve timed out after {exc.timeout_s:g}s; run `tailscale serve "
                f"status` to check; output: {sanitize_output(exc.stderr or exc.stdout)}"
            ) from exc
        if result.returncode != 0:
            output = result.stderr or result.stdout
            login_url = _extract_login_url(output)
            self._log_start_failed(port, login_url_found=login_url is not None)
            hint = f"; open {login_url} to enable it" if login_url else ""
            raise TunnelStartError(
                f"tailscale serve failed (exit {result.returncode}): {sanitize_output(output)}{hint}"
            )
        self._log_start(port, reused=False)
        return url

    def _log_start(self, port: int, reused: bool) -> None:
        log_event(
            LOGGER, logging.INFO, "tunnel.start", provider=self.name, https_port=port,
            reused=reused,
        )

    def _log_start_failed(self, port: int, login_url_found: bool) -> None:
        # Never log the login URL or command output: the URL embeds a node identifier.
        log_event(
            LOGGER, logging.WARNING, "tunnel.start_failed", provider=self.name,
            https_port=port, login_url_found=login_url_found,
        )

    async def stop(self) -> None:
        await self._runner.run(
            [self._cfg.binary, "serve", f"--https={self._cfg.https_port}", "off"],
            self._cfg.command_timeout_s,
        )
        log_event(LOGGER, logging.INFO, "tunnel.stop", provider=self.name)
