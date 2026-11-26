import base64
import stat

import pytest

from remote_terminal.auth.totp import (
    TotpVerifier,
    generate_secret,
    load_or_create_secret,
    provisioning_uri,
    totp_code,
)

RFC_SECRET = base64.b32encode(b"12345678901234567890").decode()
RFC_VECTORS_8_DIGITS = {59: "94287082", 1111111109: "07081804", 1111111111: "14050471", 1234567890: "89005924"}
PERIOD = 30
DIGITS = 6


@pytest.mark.parametrize(("moment", "expected"), RFC_VECTORS_8_DIGITS.items())
def test_rfc6238_vectors(moment, expected):
    assert totp_code(RFC_SECRET, moment, digits=8) == expected
    assert totp_code(RFC_SECRET, moment, digits=DIGITS) == expected[-DIGITS:]


def make_verifier(clock):
    return TotpVerifier(RFC_SECRET, DIGITS, PERIOD, 1, clock)


def test_skew_window(fake_clock):
    fake_clock.now = 1_000_000
    verifier = make_verifier(fake_clock)
    previous = totp_code(RFC_SECRET, fake_clock.now - PERIOD)
    assert verifier.verify(previous)
    far = totp_code(RFC_SECRET, fake_clock.now + 5 * PERIOD)
    assert not verifier.verify(far)


def test_replay_rejected(fake_clock):
    fake_clock.now = 1_000_000
    verifier = make_verifier(fake_clock)
    code = totp_code(RFC_SECRET, fake_clock.now)
    assert verifier.verify(code)
    assert not verifier.verify(code)


@pytest.mark.parametrize("bad", ["", "12345", "1234567", "abcdef", "12345٣"])
def test_malformed_codes_rejected(fake_clock, bad):
    assert not make_verifier(fake_clock).verify(bad)


def test_secret_file_created_0600_and_reused(tmp_path):
    state = tmp_path / "state"
    first = load_or_create_secret(state)
    assert stat.S_IMODE((state / "totp.secret").stat().st_mode) == 0o600
    assert load_or_create_secret(state) == first
    assert len(first) >= 32


def test_provisioning_uri_format():
    secret = generate_secret()
    uri = provisioning_uri(secret, "alice")
    assert uri == f"otpauth://totp/remote-terminal:alice?secret={secret}&issuer=remote-terminal"
