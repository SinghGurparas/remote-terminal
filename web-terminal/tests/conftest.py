import dataclasses
from pathlib import Path
from types import SimpleNamespace

import pytest

from remote_terminal.auth.rate_limiter import RateLimiter
from remote_terminal.auth.session import SessionManager
from remote_terminal.auth.tokens import OneTimeToken, PreauthStore
from remote_terminal.config import load_config
from remote_terminal.inhibit.base import RefCountedInhibitor
from remote_terminal.server import create_app
from remote_terminal.terminal.pty_session import PtySession

from fakes import TEST_ORIGIN, FakeAuthenticator, FakeClock, FakeInhibitBackend, FakeRunner
from harness import Harness

DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "config" / "default.toml"
TEST_USERNAME = "tester"
WS_SUBPROTOCOL = "rt.v1"
TEST_WATCHDOG_INTERVAL_S = 0.05
TEST_SHELL = "/bin/sh"


def replace_section(cfg, section: str, **changes):
    return dataclasses.replace(cfg, **{section: dataclasses.replace(getattr(cfg, section), **changes)})


@pytest.fixture
def cfg():
    base = load_config(DEFAULT_CONFIG)
    base = replace_section(base, "auth", min_response_ms=0)
    base = replace_section(base, "session", watchdog_interval_s=TEST_WATCHDOG_INTERVAL_S)
    base = replace_section(base, "terminal", shell=TEST_SHELL, shell_args=[])
    return replace_section(base, "server", allowed_origins=[TEST_ORIGIN])


@pytest.fixture
def fake_clock():
    return FakeClock()


@pytest.fixture
def fake_runner():
    return FakeRunner()


@pytest.fixture
def app_factory(fake_clock):
    def build(cfg, *, totp=None, authenticator=None):
        backend = FakeInhibitBackend()
        stack = SimpleNamespace(
            cfg=cfg,
            clock=fake_clock,
            authenticator=authenticator or FakeAuthenticator(),
            limiter=RateLimiter(cfg.auth.rate_limit, fake_clock),
            tokens=OneTimeToken(cfg.auth.url_token_bytes, cfg.auth.url_token_ttl_s, fake_clock),
            preauth=PreauthStore(cfg.auth.preauth_ttl_s, cfg.auth.url_token_bytes, fake_clock),
            sessions=SessionManager(cfg.session, fake_clock),
            backend=backend,
            inhibitor=RefCountedInhibitor(backend),
            totp=totp,
        )
        stack.app = create_app(
            cfg,
            username=TEST_USERNAME,
            authenticator=stack.authenticator,
            limiter=stack.limiter,
            tokens=stack.tokens,
            preauth=stack.preauth,
            totp=totp,
            sessions=stack.sessions,
            inhibitor=stack.inhibitor,
            pty_factory=lambda terminal_cfg, cols, rows: PtySession.spawn(
                terminal_cfg, cols, rows, TEST_USERNAME
            ),
            clock=fake_clock,
        )
        return stack

    return build


@pytest.fixture
async def harness(aiohttp_client, app_factory, cfg):
    stack = app_factory(cfg)
    return Harness(await aiohttp_client(stack.app), stack)
