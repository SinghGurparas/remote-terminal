import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field

from ..config import RateLimitConfig


@dataclass
class Decision:
    allowed: bool
    retry_after_s: float


@dataclass
class _Bucket:
    failures: deque = field(default_factory=deque)
    blocked_until: float = 0.0


class RateLimiter:
    """Per-IP and global failure limiter with exponential backoff and temporary lockout."""

    def __init__(self, cfg: RateLimitConfig, clock: Callable[[], float] = time.monotonic):
        self._cfg = cfg
        self._clock = clock
        self._per_ip: OrderedDict[str, _Bucket] = OrderedDict()
        self._global = _Bucket()

    def _prune(self, bucket: _Bucket, now: float) -> None:
        cutoff = now - self._cfg.failure_window_s
        while bucket.failures and bucket.failures[0] <= cutoff:
            bucket.failures.popleft()
        if bucket.blocked_until and bucket.blocked_until <= now and not bucket.failures:
            bucket.blocked_until = 0.0

    def _retry_after(self, bucket: _Bucket, now: float) -> float:
        return max(0.0, bucket.blocked_until - now)

    def check(self, ip: str) -> Decision:
        now = self._clock()
        self._prune(self._global, now)
        retry = self._retry_after(self._global, now)
        bucket = self._per_ip.get(ip)
        if bucket is not None:
            self._prune(bucket, now)
            retry = max(retry, self._retry_after(bucket, now))
        return Decision(allowed=retry <= 0, retry_after_s=retry)

    def _backoff(self, failure_count: int) -> float:
        return min(
            self._cfg.backoff_base_s * 2 ** (failure_count - 1), self._cfg.backoff_max_s
        )

    def _bucket_for(self, ip: str) -> _Bucket:
        bucket = self._per_ip.get(ip)
        if bucket is None:
            bucket = _Bucket()
            self._per_ip[ip] = bucket
            while len(self._per_ip) > self._cfg.max_tracked_ips:
                self._per_ip.popitem(last=False)
        else:
            self._per_ip.move_to_end(ip)
        return bucket

    def record_failure(self, ip: str) -> Decision:
        now = self._clock()
        bucket = self._bucket_for(ip)
        self._prune(bucket, now)
        self._prune(self._global, now)
        bucket.failures.append(now)
        self._global.failures.append(now)
        if len(bucket.failures) >= self._cfg.per_ip_max_failures:
            bucket.blocked_until = now + self._cfg.lockout_s
            bucket.failures.clear()
        else:
            bucket.blocked_until = now + self._backoff(len(bucket.failures))
        if len(self._global.failures) >= self._cfg.global_max_failures:
            self._global.blocked_until = now + self._cfg.lockout_s
            self._global.failures.clear()
        return self.check(ip)

    def record_success(self, ip: str) -> None:
        self._per_ip.pop(ip, None)
