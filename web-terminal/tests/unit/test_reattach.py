import asyncio
from remote_terminal.server import TerminalHandlers, PROTOCOL_VERSION
from fakes import FakeClock, FakeAuthenticator, FakeInhibitBackend
from remote_terminal.auth.rate_limiter import RateLimiter
from remote_terminal.auth.session import SessionManager
from remote_terminal.auth.tokens import OneTimeToken, PreauthStore
from remote_terminal.inhibit.base import RefCountedInhibitor


class DummyPty:
    def __init__(self):
        self.closed = False
        self.queue = asyncio.Queue()

    async def output(self):
        while True:
            chunk = await self.queue.get()
            if chunk is None:
                break
            yield chunk

    def write(self, data: bytes):
        pass

    def resize(self, cols: int, rows: int):
        pass

    async def wait_exit(self):
        return (0, None)

    async def close(self):
        self.closed = True
        await self.queue.put(None)


def test_handlers_teardown_and_reattach_state(cfg, fake_clock):
    backend = FakeInhibitBackend()
    inhibitor = RefCountedInhibitor(backend)
    pty = DummyPty()
    handlers = TerminalHandlers(
        cfg,
        username="tester",
        authenticator=FakeAuthenticator(),
        limiter=RateLimiter(cfg.auth.rate_limit, fake_clock),
        tokens=OneTimeToken(cfg.auth.url_token_bytes, cfg.auth.url_token_ttl_s, fake_clock),
        preauth=PreauthStore(cfg.auth.preauth_ttl_s, cfg.auth.url_token_bytes, fake_clock),
        totp=None,
        sessions=SessionManager(cfg.session, fake_clock),
        inhibitor=inhibitor,
        pty_factory=lambda c, cols, rows: pty,
        clock=fake_clock,
        allowed_origins=set(),
        ip_header="X-Forwarded-For",
    )

    handlers.active_pty = pty
    handlers.output_backlog.extend(b"hello world")
    assert handlers.active_pty is pty
    assert bytes(handlers.output_backlog) == b"hello world"

    asyncio.run(handlers._teardown_pty())
    assert handlers.active_pty is None
    assert len(handlers.output_backlog) == 0
    assert pty.closed is True
