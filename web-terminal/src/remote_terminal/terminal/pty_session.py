import asyncio
import contextlib
import fcntl
import logging
import os
import pty
import pwd
import signal
import struct
import termios
import warnings
from collections.abc import AsyncIterator, Mapping

from ..config import TerminalConfig
from ..errors import PtySpawnError
from ..logging_setup import log_event

LOGGER = logging.getLogger(__name__)
EXEC_FAILURE_EXIT_CODE = 127
EXIT_POLL_INTERVAL_S = 0.05
MAX_PENDING_INPUT_BYTES = 1024 * 1024
WINSIZE_FORMAT = "HHHH"


def resolve_shell(cfg: TerminalConfig, environ: Mapping[str, str]) -> str:
    return cfg.shell or environ.get("SHELL") or cfg.fallback_shell


def build_child_env(
    cfg: TerminalConfig, username: str, environ: Mapping[str, str]
) -> dict[str, str]:
    env = {key: environ[key] for key in cfg.env_passthrough if key in environ}
    env["HOME"] = environ.get("HOME") or pwd.getpwnam(username).pw_dir
    env["USER"] = username
    env["LOGNAME"] = username
    env["SHELL"] = resolve_shell(cfg, environ)
    env["TERM"] = cfg.term
    return env


def clamp_dimensions(cfg: TerminalConfig, cols: int, rows: int) -> tuple[int, int]:
    return (
        max(cfg.min_cols, min(cfg.max_cols, cols)),
        max(cfg.min_rows, min(cfg.max_rows, rows)),
    )


def _set_window_size(fd: int, cols: int, rows: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack(WINSIZE_FORMAT, rows, cols, 0, 0))


class PtySession:
    def __init__(self, cfg: TerminalConfig, pid: int, fd: int, loop: asyncio.AbstractEventLoop):
        self._cfg = cfg
        self._pid = pid
        self._fd = fd
        self._loop = loop
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue(cfg.output_queue_max_chunks)
        self._reader_active = False
        self._pending_input = bytearray()
        self._writer_active = False
        self._exit_status: tuple[int | None, int | None] | None = None
        self._closed = False
        self._start_reader()

    @property
    def pid(self) -> int:
        return self._pid

    @classmethod
    async def spawn(
        cls,
        cfg: TerminalConfig,
        cols: int,
        rows: int,
        username: str,
        environ: Mapping[str, str] | None = None,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> "PtySession":
        loop = loop or asyncio.get_running_loop()
        environ = os.environ if environ is None else environ
        env = build_child_env(cfg, username, environ)
        shell = env["SHELL"]
        argv = [shell, *cfg.shell_args]
        cols, rows = clamp_dimensions(cfg, cols, rows)
        # Fork happens while the PAM executor thread may exist; the child only
        # calls execvpe/_exit so no Python-level locks are touched after fork.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            pid, fd = pty.fork()
        if pid == 0:
            try:
                os.execvpe(shell, argv, env)
            finally:
                os._exit(EXEC_FAILURE_EXIT_CODE)
        try:
            _set_window_size(fd, cols, rows)
            os.set_blocking(fd, False)
        except OSError as exc:
            os.close(fd)
            raise PtySpawnError(f"pty setup failed: {exc.strerror}") from exc
        log_event(LOGGER, logging.INFO, "pty.spawn", pid=pid, shell=shell, cols=cols, rows=rows)
        return cls(cfg, pid, fd, loop)

    def _start_reader(self) -> None:
        if not self._reader_active:
            self._loop.add_reader(self._fd, self._on_readable)
            self._reader_active = True

    def _stop_reader(self) -> None:
        if self._reader_active:
            self._loop.remove_reader(self._fd)
            self._reader_active = False

    def _on_readable(self) -> None:
        try:
            data = os.read(self._fd, self._cfg.read_chunk_bytes)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._stop_reader()
            self._queue.put_nowait(None)
            return
        self._queue.put_nowait(data)
        if self._queue.full():
            self._stop_reader()
            log_event(LOGGER, logging.DEBUG, "pty.backpressure", state="paused")

    async def output(self) -> AsyncIterator[bytes]:
        while True:
            chunk = await self._queue.get()
            if chunk is None:
                return
            if not self._reader_active and not self._closed and not self._queue.full():
                self._start_reader()
                log_event(LOGGER, logging.DEBUG, "pty.backpressure", state="resumed")
            yield chunk

    def resize(self, cols: int, rows: int) -> None:
        cols, rows = clamp_dimensions(self._cfg, cols, rows)
        _set_window_size(self._fd, cols, rows)
        log_event(LOGGER, logging.DEBUG, "pty.resize", cols=cols, rows=rows)

    def write(self, data: bytes) -> None:
        if len(self._pending_input) + len(data) > MAX_PENDING_INPUT_BYTES:
            raise BufferError("pty input buffer full")
        self._pending_input.extend(data)
        self._flush_input()

    def _flush_input(self) -> None:
        while self._pending_input:
            try:
                written = os.write(self._fd, self._pending_input)
            except BlockingIOError:
                if not self._writer_active:
                    self._loop.add_writer(self._fd, self._flush_input)
                    self._writer_active = True
                return
            except OSError:
                self._pending_input.clear()
                break
            del self._pending_input[:written]
        if self._writer_active:
            self._loop.remove_writer(self._fd)
            self._writer_active = False

    def _reap(self) -> tuple[int | None, int | None] | None:
        if self._exit_status is not None:
            return self._exit_status
        try:
            pid, status = os.waitpid(self._pid, os.WNOHANG)
        except ChildProcessError:
            self._exit_status = (None, None)
            return self._exit_status
        if pid == 0:
            return None
        if os.WIFSIGNALED(status):
            self._exit_status = (None, os.WTERMSIG(status))
        else:
            self._exit_status = (os.WEXITSTATUS(status), None)
        return self._exit_status

    async def wait_exit(self) -> tuple[int | None, int | None]:
        while (status := self._reap()) is None:
            await asyncio.sleep(EXIT_POLL_INTERVAL_S)
        log_event(
            LOGGER, logging.INFO, "pty.exit", code=status[0], signal=status[1]
        )
        return status

    def _signal_group(self, sig: int) -> None:
        try:
            os.killpg(self._pid, sig)
        except (ProcessLookupError, PermissionError):
            # macOS reports EPERM instead of ESRCH for a group holding only zombies.
            pass

    async def _wait_until_reaped(self, timeout_s: float) -> bool:
        deadline = self._loop.time() + timeout_s
        while self._reap() is None:
            if self._loop.time() >= deadline:
                return False
            await asyncio.sleep(EXIT_POLL_INTERVAL_S)
        return True

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop_reader()
        if self._writer_active:
            self._loop.remove_writer(self._fd)
            self._writer_active = False
        forced = False
        if self._reap() is None:
            self._signal_group(signal.SIGHUP)
            if not await self._wait_until_reaped(self._cfg.kill_grace_s):
                forced = True
                self._signal_group(signal.SIGKILL)
                await self._wait_until_reaped(self._cfg.kill_grace_s)
        # Background jobs may outlive the shell; the group id stays valid while members remain.
        self._signal_group(signal.SIGKILL)
        os.close(self._fd)
        with contextlib.suppress(asyncio.QueueFull):
            self._queue.put_nowait(None)
        log_event(LOGGER, logging.INFO, "pty.close", pid=self._pid, forced=forced)
