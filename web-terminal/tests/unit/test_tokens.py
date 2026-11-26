from unittest import mock

from remote_terminal.auth import tokens as tokens_module
from remote_terminal.auth.tokens import OneTimeToken, PreauthStore

NBYTES = 32
TTL = 10.0


def test_single_use(fake_clock):
    otp = OneTimeToken(NBYTES, TTL, fake_clock)
    token = otp.issue()
    assert otp.consume(token) is True
    assert otp.consume(token) is False


def test_expiry(fake_clock):
    otp = OneTimeToken(NBYTES, TTL, fake_clock)
    token = otp.issue()
    fake_clock.advance(TTL + 1)
    assert otp.consume(token) is False


def test_wrong_token_does_not_consume(fake_clock):
    otp = OneTimeToken(NBYTES, TTL, fake_clock)
    token = otp.issue()
    assert otp.consume("nope") is False
    assert otp.consume(token) is True


def test_uses_constant_time_compare(fake_clock):
    otp = OneTimeToken(NBYTES, TTL, fake_clock)
    token = otp.issue()
    with mock.patch.object(tokens_module.hmac, "compare_digest", wraps=tokens_module.hmac.compare_digest) as spy:
        otp.consume(token)
    spy.assert_called_once()


def test_preauth_ttl_and_revoke(fake_clock):
    store = PreauthStore(TTL, NBYTES, fake_clock)
    value = store.issue()
    assert store.validate(value)
    store.revoke(value)
    assert not store.validate(value)
    second = store.issue()
    fake_clock.advance(TTL + 1)
    assert not store.validate(second)
    assert not store.validate(None)
