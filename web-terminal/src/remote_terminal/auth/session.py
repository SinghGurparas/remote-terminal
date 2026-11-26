import hashlib
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

from ..config import SessionConfig
from ..errors import SessionActiveError

COOKIE_VALUE_BYTES = 32
LOG_PREFIX_LENGTH = 8


@dataclass
class Session:
    id_hash: str
    created_at: float
    last_activity: float
    client_ip: str


def _hash(cookie_value: str) -> str:
    return hashlib.sha256(cookie_value.encode("utf-8")).hexdigest()


class SessionManager:
    """Holds at most one live session; only the SHA-256 of the cookie value is retained."""

    def __init__(self, cfg: SessionConfig, clock: Callable[[], float] = time.monotonic):
        self._cfg = cfg
        self._clock = clock
        self._session: Session | None = None

    def _expiry_reason(self, session: Session) -> str | None:
        now = self._clock()
        if now - session.created_at >= self._cfg.absolute_timeout_s:
            return "absolute"
        if now - session.last_activity >= self._cfg.idle_timeout_s:
            return "idle"
        return None

    def _drop_if_expired(self) -> None:
        if self._session is not None and self._expiry_reason(self._session):
            self._session = None

    def has_active(self) -> bool:
        self._drop_if_expired()
        return self._session is not None

    def create(self, client_ip: str) -> tuple[str, Session]:
        if self.has_active():
            raise SessionActiveError("a session is already active")
        cookie_value = secrets.token_urlsafe(COOKIE_VALUE_BYTES)
        now = self._clock()
        self._session = Session(_hash(cookie_value), now, now, client_ip)
        return cookie_value, self._session

    def validate(self, cookie_value: str | None) -> Session | None:
        if not cookie_value:
            return None
        self._drop_if_expired()
        session = self._session
        if session is None or session.id_hash != _hash(cookie_value):
            return None
        return session

    def expiry_reason(self, cookie_value: str) -> str | None:
        session = self._session
        if session is None or session.id_hash != _hash(cookie_value):
            return None
        return self._expiry_reason(session)

    def touch(self, cookie_value: str) -> None:
        session = self.validate(cookie_value)
        if session is not None:
            session.last_activity = self._clock()

    def destroy(self, cookie_value: str | None) -> None:
        if cookie_value and self._session and self._session.id_hash == _hash(cookie_value):
            self._session = None
