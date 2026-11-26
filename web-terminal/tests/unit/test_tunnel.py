import json
import sys
import time

import pytest

from fakes import FakeCommandRunner, FakeStreamingChild
from remote_terminal.errors import TunnelStartError, TunnelUnavailableError
from remote_terminal.tunnel.base import (
    MAX_CAPTURED_OUTPUT_BYTES,
    AsyncioCommandRunner,
    CommandResult,
    CommandTimeoutError,
    create_tunnel,
    sanitize_output,
)
from remote_terminal.tunnel.cloudflared import CloudflaredProvider
from remote_terminal.tunnel.tailscale import (
    ENABLE_HTTPS_ADMIN_URL,
    TailscaleProvider,
    _extract_login_url,
)

LOCAL_PORT = 8765
IP_HEADER = "X-Forwarded-For"


REDACTED_LOGIN_URL = "https://login.tailscale.com/f/serve?node=nREDACTED"
CERT_HOST = "host.tail1234.ts.net"
SERVE_ARGV_PREFIX = ["tailscale", "serve", "--bg"]


def status(
    state="Running",
    dns="self-dns.tail1234.ts.net.",
    cert_domains=(f"{CERT_HOST}.",),
    auth_url="",
    health=(),
):
    # Trimmed `tailscale status --json` shape with machine identifiers redacted.
    payload = {
        "Version": "1.0.0",
        "BackendState": state,
        "AuthURL": auth_url,
        "Self": {"HostName": "host", "DNSName": dns},
        "Health": list(health),
        "CertDomains": list(cert_domains) if cert_domains is not None else None,
    }
    return CommandResult(0, json.dumps(payload), "")


def serve_status(https_port, proxy=None):
    # Shape per tailscale ipn.ServeConfig; an unconfigured node prints `{}`.
    if proxy is None:
        return CommandResult(0, "{}", "")
    config = {
        "TCP": {str(https_port): {"HTTPS": True}},
        "Web": {f"{CERT_HOST}:{https_port}": {"Handlers": {"/": {"Proxy": proxy}}}},
    }
    return CommandResult(0, json.dumps(config), "")


def ok():
    return CommandResult(0, "", "")


async def start_provider(cfg, results):
    runner = FakeCommandRunner(results)
    provider = TailscaleProvider(cfg.tunnel.tailscale, runner, IP_HEADER)
    return runner, provider


async def test_tailscale_argv_and_url(cfg):
    port = cfg.tunnel.tailscale.https_port
    runner, provider = await start_provider(cfg, [status(), serve_status(port), ok(), ok()])
    url = await provider.start(LOCAL_PORT)
    assert url == f"https://{CERT_HOST}:{port}/"
    assert runner.run_calls[0] == ["tailscale", "status", "--json"]
    assert runner.run_calls[1] == ["tailscale", "serve", "status", "--json"]
    assert runner.run_calls[2] == [
        *SERVE_ARGV_PREFIX, f"--https={port}", f"http://127.0.0.1:{LOCAL_PORT}",
    ]
    await provider.stop()
    assert runner.run_calls[3] == ["tailscale", "serve", f"--https={port}", "off"]


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"state": "NeedsLogin", "auth_url": REDACTED_LOGIN_URL}, "tailscale up"),
        ({"state": "NeedsLogin", "auth_url": REDACTED_LOGIN_URL}, REDACTED_LOGIN_URL),
        ({"state": "Stopped"}, "stopped"),
        ({"state": "NeedsMachineAuth"}, "approval"),
        ({"cert_domains": None}, ENABLE_HTTPS_ADMIN_URL),
        ({"cert_domains": ()}, "HTTPS certificates are not enabled"),
        ({"dns": ""}, "MagicDNS is disabled"),
        ({"state": "Stopped", "health": ["Tailscale is stopped."]}, "Tailscale is stopped."),
    ],
)
async def test_tailscale_precondition_failures_skip_serve(cfg, kwargs, expected):
    runner, provider = await start_provider(cfg, [status(**kwargs)])
    with pytest.raises(TunnelStartError) as info:
        await provider.start(LOCAL_PORT)
    assert expected in str(info.value)
    assert len(runner.run_calls) == 1


async def test_tailscale_ignores_non_login_auth_url(cfg):
    _, provider = await start_provider(
        cfg, [status(state="NeedsLogin", auth_url="https://evil.example/x")]
    )
    with pytest.raises(TunnelStartError) as info:
        await provider.start(LOCAL_PORT)
    assert "evil.example" not in str(info.value)


@pytest.mark.parametrize("result", [CommandResult(1, "", "x"), CommandResult(0, "not json", "")])
async def test_tailscale_bad_status_output(cfg, result):
    _, provider = await start_provider(cfg, [result])
    with pytest.raises(TunnelStartError):
        await provider.start(LOCAL_PORT)


async def test_tailscale_bad_status_json_message(cfg):
    _, provider = await start_provider(cfg, [CommandResult(0, "not json", "")])
    with pytest.raises(TunnelStartError, match="unexpected tailscale status output"):
        await provider.start(LOCAL_PORT)


async def test_tailscale_serve_timeout_surfaces_login_url(cfg):
    port = cfg.tunnel.tailscale.https_port
    timeout = CommandTimeoutError(
        "tailscale", 10, "", f"To enable HTTPS, visit:\n {REDACTED_LOGIN_URL}\n"
    )
    _, provider = await start_provider(cfg, [status(), serve_status(port), timeout])
    with pytest.raises(TunnelStartError) as info:
        await provider.start(LOCAL_PORT)
    assert REDACTED_LOGIN_URL in str(info.value)
    assert "timed out after 10s" in str(info.value)


async def test_tailscale_serve_timeout_without_url(cfg):
    port = cfg.tunnel.tailscale.https_port
    timeout = CommandTimeoutError("tailscale", 10, "", "\x1b[31mstuck\x1b[0m")
    _, provider = await start_provider(cfg, [status(), serve_status(port), timeout])
    with pytest.raises(TunnelStartError) as info:
        await provider.start(LOCAL_PORT)
    assert "timed out after 10s" in str(info.value)
    assert "stuck" in str(info.value)
    assert "\x1b" not in str(info.value)


async def test_tailscale_serve_nonzero_exit(cfg):
    port = cfg.tunnel.tailscale.https_port
    failed = CommandResult(1, "", "boom")
    _, provider = await start_provider(cfg, [status(), serve_status(port), failed])
    with pytest.raises(TunnelStartError, match="exit 1.*boom"):
        await provider.start(LOCAL_PORT)


async def test_tailscale_reuses_identical_serve_config(cfg):
    port = cfg.tunnel.tailscale.https_port
    existing = serve_status(port, f"http://127.0.0.1:{LOCAL_PORT}")
    runner, provider = await start_provider(cfg, [status(), existing])
    assert await provider.start(LOCAL_PORT) == f"https://{CERT_HOST}:{port}/"
    assert len(runner.run_calls) == 2


async def test_tailscale_refuses_port_used_for_other_target(cfg):
    port = cfg.tunnel.tailscale.https_port
    other = serve_status(port, "http://127.0.0.1:9999")
    _, provider = await start_provider(cfg, [status(), other])
    with pytest.raises(TunnelStartError, match=f"--https={port} off"):
        await provider.start(LOCAL_PORT)


@pytest.mark.parametrize(
    "text",
    [
        "see https://evil.example/ now",
        "see https://login.tailscale.com.evil.com/x now",
        "see https://login.tailscale.com@evil.com/x now",
        "see http://login.tailscale.com/x now",
    ],
)
def test_extract_login_url_rejects_lookalikes(text):
    assert _extract_login_url(text) is None


def test_extract_login_url_strips_punctuation_and_ansi():
    text = f"\x1b[1mvisit {REDACTED_LOGIN_URL}).\x1b[0m"
    assert _extract_login_url(text) == REDACTED_LOGIN_URL


def test_sanitize_output_truncates():
    assert len(sanitize_output("a" * 10_000)) < MAX_CAPTURED_OUTPUT_BYTES


async def test_missing_binary_raises_unavailable(cfg):
    tailscale = cfg.tunnel.tailscale.__class__(
        binary="definitely-not-installed-xyz", https_port=8443, command_timeout_s=1.0
    )
    with pytest.raises(TunnelUnavailableError):
        await TailscaleProvider(tailscale, AsyncioCommandRunner(), IP_HEADER).start(LOCAL_PORT)


REAL_TIMEOUT_S = 0.5
MAX_TIMEOUT_TEST_DURATION_S = 5


async def test_runner_timeout_captures_partial_output_and_kills_child():
    script = f"print({REDACTED_LOGIN_URL!r}, flush=True); import time; time.sleep(30)"
    started = time.monotonic()
    with pytest.raises(CommandTimeoutError) as info:
        await AsyncioCommandRunner().run([sys.executable, "-c", script], REAL_TIMEOUT_S)
    assert REDACTED_LOGIN_URL in info.value.stdout
    assert time.monotonic() - started < MAX_TIMEOUT_TEST_DURATION_S


async def test_runner_caps_captured_output():
    script = f"import sys; sys.stdout.write('x' * {MAX_CAPTURED_OUTPUT_BYTES * 10})"
    result = await AsyncioCommandRunner().run([sys.executable, "-c", script], 10)
    assert result.returncode == 0
    assert len(result.stdout) == MAX_CAPTURED_OUTPUT_BYTES


def cloudflared_cfg(cfg, accept, timeout=0.2):
    return cfg.tunnel.cloudflared.__class__(
        binary="cloudflared", startup_timeout_s=timeout, accept_edge_tls_termination=accept
    )


async def test_cloudflared_refuses_without_ack(cfg):
    runner = FakeCommandRunner()
    with pytest.raises(TunnelStartError):
        await CloudflaredProvider(cloudflared_cfg(cfg, False), runner).start(LOCAL_PORT)
    assert runner.spawn_calls == []


async def test_cloudflared_parses_url(cfg):
    child = FakeStreamingChild(["noise", "INF https://quiet-fox-123.trycloudflare.com ok"], hang_after=True)
    runner = FakeCommandRunner(child=child)
    provider = CloudflaredProvider(cloudflared_cfg(cfg, True), runner)
    assert await provider.start(LOCAL_PORT) == "https://quiet-fox-123.trycloudflare.com/"
    assert runner.spawn_calls[0] == [
        "cloudflared", "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{LOCAL_PORT}"
    ]
    assert provider.client_ip_header() == "CF-Connecting-IP"
    await provider.stop()
    assert child.terminated


async def test_cloudflared_timeout(cfg):
    child = FakeStreamingChild(["no url here"], hang_after=True)
    provider = CloudflaredProvider(cloudflared_cfg(cfg, True), FakeCommandRunner(child=child))
    with pytest.raises(TunnelStartError):
        await provider.start(LOCAL_PORT)
    assert child.terminated


def test_create_tunnel_none(cfg):
    import dataclasses

    none_cfg = dataclasses.replace(cfg.tunnel, provider="none")
    assert create_tunnel(none_cfg, FakeCommandRunner(), IP_HEADER) is None
