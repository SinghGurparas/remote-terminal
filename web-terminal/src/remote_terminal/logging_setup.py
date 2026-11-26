import contextvars
import json
import logging
import sys
import uuid
from datetime import datetime, timezone

from .config import LoggingConfig

REDACTED_KEYS = frozenset(
    {"password", "token", "totp", "cookie", "authorization", "secret"}
)
REDACTED_VALUE = "[REDACTED]"
ROOT_LOGGER_NAME = "remote_terminal"
EVENT_ATTR = "rt_event"
FIELDS_ATTR = "rt_fields"
NO_CORRELATION = "-"

correlation_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "correlation_id", default=NO_CORRELATION
)


def new_correlation_id() -> str:
    return uuid.uuid4().hex


def _is_sensitive(key: str) -> bool:
    return key.lower() in REDACTED_KEYS


def _redact(value):
    if isinstance(value, dict):
        return {
            k: REDACTED_VALUE if _is_sensitive(str(k)) else _redact(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "event": getattr(record, EVENT_ATTR, record.getMessage()),
            "correlation_id": correlation_id.get(),
            "logger": record.name,
        }
        payload.update(_redact(getattr(record, FIELDS_ATTR, {})))
        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__
        return json.dumps(payload, default=str, separators=(",", ":"))


def configure_logging(cfg: LoggingConfig) -> None:
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    logger.handlers.clear()
    logger.setLevel(cfg.level.upper())
    logger.propagate = False
    handler = logging.FileHandler(cfg.file) if cfg.file else logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)


def log_event(logger: logging.Logger, level: int, event: str, **fields) -> None:
    logger.log(level, event, extra={EVENT_ATTR: event, FIELDS_ATTR: fields})
