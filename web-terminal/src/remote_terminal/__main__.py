import argparse
import asyncio
import getpass
import json
import logging
import math
import shutil
import sys
from pathlib import Path

from .auth.pam import PamAuthenticator, load_libpam
from .auth.totp import load_or_create_secret, provisioning_uri
from .config import Config, load_config
from .errors import RemoteTerminalError
from .logging_setup import (
    ROOT_LOGGER_NAME,
    configure_logging,
    correlation_id,
    log_event,
    new_correlation_id,
)
from .server import PROJECT_ROOT, run_server

# __name__ is "__main__" under `python -m`, which would bypass the configured handler.
LOGGER = logging.getLogger(f"{ROOT_LOGGER_NAME}.cli")
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "default.toml"
EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_CONFIG_ERROR = 2
OPTIONAL_TOOLS = ("tailscale", "cloudflared", "caffeinate", "systemd-inhibit")
COMMANDS = ("run", "totp-init", "check", "pam-check", "info")
INFO_FIELD_SEPARATOR = "\t"


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="remote_terminal")
    parser.add_argument("command", nargs="?", default="run", choices=COMMANDS)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--config-override", type=Path, default=None)
    return parser.parse_args(argv)


def _check(cfg: Config) -> int:
    findings = {"tools": {tool: shutil.which(tool) for tool in OPTIONAL_TOOLS}}
    try:
        load_libpam()
        findings["pam"] = "ok"
    except RemoteTerminalError as exc:
        findings["pam"] = exc.code
    findings["provider"] = cfg.tunnel.provider
    findings["totp_required"] = cfg.totp_required()
    sys.stdout.write(json.dumps(findings, indent=2) + "\n")
    return EXIT_OK


def _pam_check(cfg: Config) -> int:
    """Manual spike: verifies the real OS password once; the password is never stored or logged."""
    username = getpass.getuser()
    password = getpass.getpass(f"OS password for {username} (not echoed): ")
    verified = PamAuthenticator(cfg.auth.pam_service).authenticate(username, password)
    sys.stdout.write("PAM authentication " + ("succeeded\n" if verified else "failed\n"))
    return EXIT_OK if verified else EXIT_FAILURE


def _info(cfg: Config) -> int:
    """Tab-separated values consumed by start.sh and bootstrap.sh."""
    fields = (
        str(cfg.state_dir()),
        cfg.server.port,
        math.ceil(cfg.server.shutdown_grace_s),
        cfg.tunnel.provider,
        cfg.auth.rate_limit.global_max_failures,
    )
    sys.stdout.write(INFO_FIELD_SEPARATOR.join(map(str, fields)) + "\n")
    return EXIT_OK


def _totp_init(cfg: Config) -> int:
    secret = load_or_create_secret(cfg.state_dir())
    sys.stdout.write(provisioning_uri(secret, getpass.getuser()) + "\n")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        cfg = load_config(args.config, args.config_override)
    except RemoteTerminalError as exc:
        sys.stderr.write(f"{exc.code}: {exc.message}\n")
        return EXIT_CONFIG_ERROR
    if args.command == "info":
        return _info(cfg)
    configure_logging(cfg.logging)
    correlation_id.set(new_correlation_id())
    log_event(LOGGER, logging.INFO, "config.loaded", path=str(args.config))
    if args.command == "check":
        return _check(cfg)
    if args.command == "pam-check":
        return _pam_check(cfg)
    if args.command == "totp-init":
        return _totp_init(cfg)
    try:
        asyncio.run(run_server(cfg))
    except RemoteTerminalError as exc:
        log_event(LOGGER, logging.ERROR, "server.error", code=exc.code, error=exc.message)
        return EXIT_FAILURE
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
