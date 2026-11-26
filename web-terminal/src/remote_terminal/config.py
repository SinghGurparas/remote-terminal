import dataclasses
import tomllib
import typing
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigError, NonLoopbackBindError

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
REQUIRE_TOTP_MODES = frozenset({"auto", "always", "never"})
TUNNEL_PROVIDERS = frozenset({"tailscale", "cloudflared", "none"})
LOG_FORMATS = frozenset({"json"})
MAX_PORT = 65535


@dataclass(frozen=True)
class ServerConfig:
    bind_host: str
    port: int
    require_forwarded_https: bool
    client_ip_header: str
    allowed_origins: list[str]
    max_request_body_bytes: int
    max_ws_message_bytes: int
    shutdown_grace_s: float
    web_root: str


@dataclass(frozen=True)
class LoggingConfig:
    level: str
    format: str
    file: str


@dataclass(frozen=True)
class PathsConfig:
    state_dir: str


@dataclass(frozen=True)
class RateLimitConfig:
    per_ip_max_failures: int
    global_max_failures: int
    failure_window_s: float
    lockout_s: float
    backoff_base_s: float
    backoff_max_s: float
    max_tracked_ips: int


@dataclass(frozen=True)
class AuthConfig:
    pam_service: str
    url_token_bytes: int
    url_token_ttl_s: float
    preauth_ttl_s: float
    require_totp: str
    totp_digits: int
    totp_period_s: int
    totp_skew_steps: int
    min_response_ms: int
    max_password_length: int
    max_token_length: int
    rate_limit: RateLimitConfig


@dataclass(frozen=True)
class SessionConfig:
    idle_timeout_s: float
    absolute_timeout_s: float
    ws_heartbeat_s: float
    watchdog_interval_s: float
    backlog_bytes: int
    cookie_name: str
    preauth_cookie_name: str


@dataclass(frozen=True)
class TerminalConfig:
    shell: str
    fallback_shell: str
    shell_args: list[str]
    term: str
    default_cols: int
    default_rows: int
    min_cols: int
    max_cols: int
    min_rows: int
    max_rows: int
    read_chunk_bytes: int
    output_queue_max_chunks: int
    kill_grace_s: float
    env_passthrough: list[str]


@dataclass(frozen=True)
class InhibitConfig:
    enabled: bool
    macos_caffeinate_flags: list[str]
    linux_what: str
    linux_why: str
    linux_who: str


@dataclass(frozen=True)
class TailscaleConfig:
    binary: str
    https_port: int
    command_timeout_s: float


@dataclass(frozen=True)
class CloudflaredConfig:
    binary: str
    startup_timeout_s: float
    accept_edge_tls_termination: bool


@dataclass(frozen=True)
class TunnelConfig:
    provider: str
    tailscale: TailscaleConfig
    cloudflared: CloudflaredConfig


@dataclass(frozen=True)
class Config:
    server: ServerConfig
    logging: LoggingConfig
    paths: PathsConfig
    auth: AuthConfig
    session: SessionConfig
    terminal: TerminalConfig
    inhibit: InhibitConfig
    tunnel: TunnelConfig

    def totp_required(self) -> bool:
        mode = self.auth.require_totp
        if mode == "auto":
            return self.tunnel.provider == "cloudflared"
        return mode == "always"

    def state_dir(self) -> Path:
        return Path(self.paths.state_dir).expanduser()


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _check_type(value, expected, where: str):
    origin = typing.get_origin(expected)
    if origin is list:
        (item_type,) = typing.get_args(expected)
        if not isinstance(value, list):
            raise ConfigError(f"{where}: expected a list")
        for item in value:
            _check_type(item, item_type, where)
        return value
    if expected is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{where}: expected a number")
        return float(value)
    if expected is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{where}: expected an integer")
        return value
    if not isinstance(value, expected):
        raise ConfigError(f"{where}: expected {expected.__name__}")
    return value


def _build(cls, data: dict, where: str):
    if not isinstance(data, dict):
        raise ConfigError(f"{where}: expected a table")
    hints = typing.get_type_hints(cls)
    unknown = set(data) - set(hints)
    if unknown:
        raise ConfigError(f"{where}: unknown keys {sorted(unknown)}")
    missing = set(hints) - set(data)
    if missing:
        raise ConfigError(f"{where}: missing keys {sorted(missing)}")
    values = {}
    for name, hint in hints.items():
        path = f"{where}.{name}"
        if dataclasses.is_dataclass(hint):
            values[name] = _build(hint, data[name], path)
        else:
            values[name] = _check_type(data[name], hint, path)
    return cls(**values)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ConfigError(message)


def validate(cfg: Config) -> None:
    server, auth, session = cfg.server, cfg.auth, cfg.session
    terminal, limit = cfg.terminal, cfg.auth.rate_limit
    if server.bind_host not in LOOPBACK_HOSTS:
        raise NonLoopbackBindError(
            f"server.bind_host must be one of {sorted(LOOPBACK_HOSTS)}"
        )
    _require(1 <= server.port <= MAX_PORT, "server.port out of range")
    _require(
        1 <= cfg.tunnel.tailscale.https_port <= MAX_PORT,
        "tunnel.tailscale.https_port out of range",
    )
    _require(server.max_request_body_bytes > 0, "server.max_request_body_bytes > 0")
    _require(server.max_ws_message_bytes > 0, "server.max_ws_message_bytes > 0")
    _require(
        session.idle_timeout_s > 0 and session.idle_timeout_s <= session.absolute_timeout_s,
        "session.idle_timeout_s must be > 0 and <= absolute_timeout_s",
    )
    _require(session.ws_heartbeat_s > 0, "session.ws_heartbeat_s > 0")
    _require(session.watchdog_interval_s > 0, "session.watchdog_interval_s > 0")
    _require(session.backlog_bytes >= 1024, "session.backlog_bytes must be >= 1024")
    _require(
        0 < terminal.min_cols <= terminal.default_cols <= terminal.max_cols,
        "terminal cols must satisfy 0 < min <= default <= max",
    )
    _require(
        0 < terminal.min_rows <= terminal.default_rows <= terminal.max_rows,
        "terminal rows must satisfy 0 < min <= default <= max",
    )
    _require(terminal.output_queue_max_chunks > 0, "terminal.output_queue_max_chunks > 0")
    _require(auth.require_totp in REQUIRE_TOTP_MODES, "auth.require_totp invalid")
    _require(cfg.tunnel.provider in TUNNEL_PROVIDERS, "tunnel.provider invalid")
    _require(cfg.logging.format in LOG_FORMATS, "logging.format invalid")
    _require(auth.url_token_bytes >= 16, "auth.url_token_bytes must be >= 16")
    _require(auth.totp_digits in (6, 7, 8), "auth.totp_digits must be 6..8")
    _require(limit.per_ip_max_failures > 0, "rate_limit.per_ip_max_failures > 0")
    _require(limit.global_max_failures > 0, "rate_limit.global_max_failures > 0")
    _require(limit.max_tracked_ips > 0, "rate_limit.max_tracked_ips > 0")
    _require(
        0 < limit.backoff_base_s <= limit.backoff_max_s,
        "rate_limit backoff must satisfy 0 < base <= max",
    )


def _read_toml(path: Path) -> dict:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc


def load_config(path: Path, override: Path | None = None) -> Config:
    data = _read_toml(path)
    if override is not None:
        data = _deep_merge(data, _read_toml(override))
    cfg = _build(Config, data, "config")
    validate(cfg)
    return cfg



