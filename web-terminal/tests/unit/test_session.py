import pytest

from remote_terminal.auth.session import SessionManager
from remote_terminal.errors import SessionActiveError


def test_create_validate_and_hash_only(cfg, fake_clock):
    manager = SessionManager(cfg.session, fake_clock)
    cookie, session = manager.create("1.2.3.4")
    assert manager.validate(cookie) is session
    assert cookie not in session.id_hash
    assert len(session.id_hash) == 64
    assert manager.validate("wrong") is None


def test_idle_expiry_and_touch(cfg, fake_clock):
    manager = SessionManager(cfg.session, fake_clock)
    cookie, _ = manager.create("ip")
    fake_clock.advance(cfg.session.idle_timeout_s - 1)
    manager.touch(cookie)
    fake_clock.advance(cfg.session.idle_timeout_s - 1)
    assert manager.validate(cookie) is not None
    fake_clock.advance(cfg.session.idle_timeout_s)
    assert manager.expiry_reason(cookie) == "idle"
    assert manager.validate(cookie) is None


def test_absolute_expiry(cfg, fake_clock):
    manager = SessionManager(cfg.session, fake_clock)
    cookie, _ = manager.create("ip")
    for _ in range(int(cfg.session.absolute_timeout_s // (cfg.session.idle_timeout_s - 1)) + 1):
        fake_clock.advance(cfg.session.idle_timeout_s - 1)
        manager.touch(cookie)
    assert manager.validate(cookie) is None


def test_second_create_rejected_then_destroy_frees(cfg, fake_clock):
    manager = SessionManager(cfg.session, fake_clock)
    cookie, _ = manager.create("ip")
    with pytest.raises(SessionActiveError):
        manager.create("ip2")
    manager.destroy(cookie)
    assert not manager.has_active()
    manager.create("ip3")
