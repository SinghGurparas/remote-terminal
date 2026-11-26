import dataclasses
from pathlib import Path

import pytest

from conftest import DEFAULT_CONFIG, replace_section
from remote_terminal.config import load_config, validate
from remote_terminal.errors import ConfigError, NonLoopbackBindError


def write_override(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "override.toml"
    path.write_text(text)
    return path


def test_defaults_parse():
    cfg = load_config(DEFAULT_CONFIG)
    assert cfg.server.bind_host == "127.0.0.1"
    assert cfg.tunnel.provider == "tailscale"
    assert cfg.auth.rate_limit.per_ip_max_failures == 3


def test_override_merges_deeply(tmp_path):
    override = write_override(tmp_path, "[auth.rate_limit]\nlockout_s = 99\n")
    cfg = load_config(DEFAULT_CONFIG, override)
    assert cfg.auth.rate_limit.lockout_s == 99
    assert cfg.auth.rate_limit.per_ip_max_failures == 3


def test_unknown_key_rejected(tmp_path):
    override = write_override(tmp_path, "[server]\nbogus = 1\n")
    with pytest.raises(ConfigError):
        load_config(DEFAULT_CONFIG, override)


def test_wrong_type_rejected(tmp_path):
    override = write_override(tmp_path, '[server]\nport = "x"\n')
    with pytest.raises(ConfigError):
        load_config(DEFAULT_CONFIG, override)


def test_non_loopback_bind_refused(tmp_path):
    override = write_override(tmp_path, '[server]\nbind_host = "0.0.0.0"\n')
    with pytest.raises(NonLoopbackBindError):
        load_config(DEFAULT_CONFIG, override)


def test_idle_greater_than_absolute_rejected(cfg):
    bad = replace_section(cfg, "session", idle_timeout_s=10, absolute_timeout_s=5)
    with pytest.raises(ConfigError):
        validate(bad)


def test_bad_enum_rejected(cfg):
    with pytest.raises(ConfigError):
        validate(replace_section(cfg, "auth", require_totp="maybe"))


def test_port_range_rejected(cfg):
    with pytest.raises(ConfigError):
        validate(replace_section(cfg, "server", port=70000))


@pytest.mark.parametrize(
    ("mode", "provider", "expected"),
    [
        ("auto", "cloudflared", True),
        ("auto", "tailscale", False),
        ("always", "tailscale", True),
        ("never", "cloudflared", False),
    ],
)
def test_totp_required_logic(cfg, mode, provider, expected):
    tunnel = dataclasses.replace(cfg.tunnel, provider=provider)
    changed = dataclasses.replace(replace_section(cfg, "auth", require_totp=mode), tunnel=tunnel)
    assert changed.totp_required() is expected


def test_state_dir_expands_home(cfg):
    assert "~" not in str(cfg.state_dir())
