import asyncio
import logging
import os
import signal
import sys
from collections.abc import Sequence
from typing import Protocol

from ..config import InhibitConfig
from ..errors import InhibitError
from ..logging_setup import log_event

LOGGER = logging.getLogger(__name__)
MACOS_PLATFORM = "darwin"
LINUX_PLATFORM_PREFIX = "linux"


class ChildHandle(Protocol):
    pid: int

    def terminate(self) -> None: ...

    async def wait(self) -> int | None: ...


class SubprocessRunner(Protocol):
    async def spawn(self, argv: Sequence[str]) -> ChildHandle: ...


class SleepInhibitor(Protocol):
    name: str

    async def start(self) -> None: ...

    async def stop(self) -> None: ...


class _AsyncioChild:
    def __init__(self, process: asyncio.subprocess.Process):
        self._process = process
        self.pid = process.pid

    def terminate(self) -> None:
        try:
            os.killpg(self.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    async def wait(self) -> int | None:
        return await self._process.wait()


class AsyncioSubprocessRunner:
    async def spawn(self, argv: Sequence[str]) -> ChildHandle:
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as exc:
            raise InhibitError(f"cannot start {argv[0]}: {exc.strerror}") from exc
        return _AsyncioChild(process)


class ProcessInhibitor:
    """Holds a sleep inhibition for as long as a helper child process lives."""

    name = "process"

    def __init__(self, runner: SubprocessRunner, argv: Sequence[str]):
        self._runner = runner
        self._argv = list(argv)
        self._child: ChildHandle | None = None

    async def start(self) -> None:
        self._child = await self._runner.spawn(self._argv)

    async def stop(self) -> None:
        child, self._child = self._child, None
        if child is not None:
            child.terminate()
            await child.wait()


class NullInhibitor:
    name = "null"

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


class RefCountedInhibitor:
    def __init__(self, backend: SleepInhibitor):
        self._backend = backend
        self._count = 0
        self._lock = asyncio.Lock()

    @property
    def count(self) -> int:
        return self._count

    async def acquire(self) -> None:
        async with self._lock:
            if self._count == 0:
                try:
                    await self._backend.start()
                except InhibitError as exc:
                    log_event(LOGGER, logging.ERROR, "inhibit.error", error=exc.code)
                    raise
            self._count += 1
            log_event(
                LOGGER, logging.INFO, "inhibit.acquire", count=self._count, backend=self._backend.name
            )

    async def release(self) -> None:
        async with self._lock:
            if self._count == 0:
                return
            self._count -= 1
            if self._count == 0:
                await self._backend.stop()
            log_event(
                LOGGER, logging.INFO, "inhibit.release", count=self._count, backend=self._backend.name
            )


def create_inhibitor(
    cfg: InhibitConfig,
    platform: str = sys.platform,
    runner: SubprocessRunner | None = None,
) -> RefCountedInhibitor:
    if not cfg.enabled:
        return RefCountedInhibitor(NullInhibitor())
    runner = runner or AsyncioSubprocessRunner()
    server_pid = os.getpid()
    if platform == MACOS_PLATFORM:
        from .macos import caffeinate_inhibitor

        return RefCountedInhibitor(caffeinate_inhibitor(runner, cfg, server_pid))
    if platform.startswith(LINUX_PLATFORM_PREFIX):
        from .linux import systemd_inhibitor

        return RefCountedInhibitor(systemd_inhibitor(runner, cfg, server_pid))
    raise InhibitError(f"sleep inhibit unsupported on platform {platform}")
