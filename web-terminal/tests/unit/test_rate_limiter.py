import dataclasses

from remote_terminal.auth.rate_limiter import RateLimiter


def make(cfg, clock, **changes):
    return RateLimiter(dataclasses.replace(cfg.auth.rate_limit, **changes), clock)


def test_backoff_doubles_and_caps(cfg, fake_clock):
    limiter = make(cfg, fake_clock, per_ip_max_failures=10, global_max_failures=100,
                   backoff_base_s=1.0, backoff_max_s=3.0)
    delays = []
    for _ in range(4):
        delays.append(limiter.record_failure("a").retry_after_s)
        fake_clock.advance(10)
    assert delays == [1.0, 2.0, 3.0, 3.0]


def test_lockout_then_unlock(cfg, fake_clock):
    limiter = make(cfg, fake_clock, global_max_failures=100)
    for _ in range(3):
        limiter.record_failure("a")
        fake_clock.advance(cfg.auth.rate_limit.backoff_max_s)
    assert not limiter.check("a").allowed
    fake_clock.advance(cfg.auth.rate_limit.lockout_s + 1)
    assert limiter.check("a").allowed
    assert limiter.check("a").retry_after_s == 0


def test_lockout_blocks_until_expiry(cfg, fake_clock):
    limiter = make(cfg, fake_clock, global_max_failures=100)
    for _ in range(3):
        limiter.record_failure("a")
        fake_clock.advance(cfg.auth.rate_limit.backoff_max_s)
    decision = limiter.check("a")
    assert not decision.allowed
    assert decision.retry_after_s > 0


def test_success_resets_ip(cfg, fake_clock):
    limiter = make(cfg, fake_clock, global_max_failures=100)
    limiter.record_failure("a")
    limiter.record_success("a")
    assert limiter.check("a").allowed


def test_global_lockout_across_ips(cfg, fake_clock):
    limiter = make(cfg, fake_clock, per_ip_max_failures=100)
    for ip in ("a", "b", "c"):
        limiter.record_failure(ip)
        fake_clock.advance(cfg.auth.rate_limit.backoff_max_s)
    assert not limiter.check("fresh-ip").allowed


def test_lru_eviction(cfg, fake_clock):
    limiter = make(cfg, fake_clock, max_tracked_ips=2, per_ip_max_failures=100, global_max_failures=100)
    for ip in ("a", "b", "c"):
        limiter.record_failure(ip)
    assert len(limiter._per_ip) == 2
    assert "a" not in limiter._per_ip


def test_window_expiry(cfg, fake_clock):
    limiter = make(cfg, fake_clock, per_ip_max_failures=2, global_max_failures=100,
                   backoff_base_s=1.0)
    limiter.record_failure("a")
    fake_clock.advance(cfg.auth.rate_limit.failure_window_s + 1)
    decision = limiter.record_failure("a")
    assert decision.retry_after_s == 1.0
