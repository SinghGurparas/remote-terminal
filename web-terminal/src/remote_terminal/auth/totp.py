import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

SECRET_BYTES = 20
SECRET_FILE_NAME = "totp.secret"
SECRET_FILE_MODE = 0o600
STATE_DIR_MODE = 0o700
DEFAULT_ISSUER = "remote-terminal"


def generate_secret() -> str:
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode("ascii")


def _decode(secret_b32: str) -> bytes:
    padded = secret_b32.upper() + "=" * (-len(secret_b32) % 8)
    return base64.b32decode(padded)


def _hotp(key: bytes, counter: int, digits: int) -> str:
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**digits).zfill(digits)


def totp_code(secret_b32: str, for_time: float, digits: int = 6, period: int = 30) -> str:
    return _hotp(_decode(secret_b32), int(for_time // period), digits)


class TotpVerifier:
    def __init__(
        self,
        secret_b32: str,
        digits: int,
        period: int,
        skew_steps: int,
        clock: Callable[[], float] = time.time,
    ):
        self._key = _decode(secret_b32)
        self._digits = digits
        self._period = period
        self._skew = skew_steps
        self._clock = clock
        self._last_used_step = -1

    def verify(self, code: str) -> bool:
        if not (code.isascii() and code.isdigit() and len(code) == self._digits):
            return False
        current = int(self._clock() // self._period)
        matched_step = None
        for step in range(current - self._skew, current + self._skew + 1):
            expected = _hotp(self._key, step, self._digits)
            if hmac.compare_digest(expected, code) and matched_step is None:
                matched_step = step
        if matched_step is None or matched_step <= self._last_used_step:
            return False
        self._last_used_step = matched_step
        return True


def load_or_create_secret(state_dir: Path) -> str:
    state_dir.mkdir(mode=STATE_DIR_MODE, parents=True, exist_ok=True)
    path = state_dir / SECRET_FILE_NAME
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, SECRET_FILE_MODE)
    except FileExistsError:
        return path.read_text(encoding="ascii").strip()
    secret = generate_secret()
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(secret)
    return secret


def provisioning_uri(secret_b32: str, account: str, issuer: str = DEFAULT_ISSUER) -> str:
    label = f"{quote(issuer)}:{quote(account)}"
    return f"otpauth://totp/{label}?secret={secret_b32}&issuer={quote(issuer)}"
