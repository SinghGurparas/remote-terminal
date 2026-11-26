import hashlib
import hmac
import secrets
import time
from collections.abc import Callable


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


class OneTimeToken:
    def __init__(self, nbytes: int, ttl_s: float, clock: Callable[[], float] = time.monotonic):
        self._nbytes = nbytes
        self._ttl_s = ttl_s
        self._clock = clock
        self._digest: bytes | None = None
        self._expires_at = 0.0

    def issue(self) -> str:
        token = secrets.token_urlsafe(self._nbytes)
        self._digest = _digest(token)
        self._expires_at = self._clock() + self._ttl_s
        return token

    def consume(self, candidate: str) -> bool:
        stored = self._digest
        if stored is None or self._clock() >= self._expires_at:
            return False
        if not hmac.compare_digest(stored, _digest(candidate)):
            return False
        self._digest = None
        return True


class PreauthStore:
    def __init__(self, ttl_s: float, nbytes: int, clock: Callable[[], float] = time.monotonic):
        self._ttl_s = ttl_s
        self._nbytes = nbytes
        self._clock = clock
        self._entries: dict[bytes, float] = {}

    def _purge(self) -> None:
        now = self._clock()
        self._entries = {k: exp for k, exp in self._entries.items() if exp > now}

    def issue(self) -> str:
        self._purge()
        value = secrets.token_urlsafe(self._nbytes)
        self._entries[_digest(value)] = self._clock() + self._ttl_s
        return value

    def validate(self, cookie_value: str | None) -> bool:
        if not cookie_value:
            return False
        self._purge()
        return _digest(cookie_value) in self._entries

    def revoke(self, cookie_value: str | None) -> None:
        if cookie_value:
            self._entries.pop(_digest(cookie_value), None)
