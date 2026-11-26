import asyncio
import contextlib
import os
import re
import signal
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from ..config import TunnelConfig
from ..errors import TunnelStartError, TunnelUnavailableError

LOOPBACK_URL_TEMPLATE = "http://127.0.0.1:{port}"
UNAVAILABLE_HINT = "install it and make sure it is on PATH"
MAX_CAPTURED_OUTPUT_BYTES = 16384
PIPE_READ_CHUNK_BYTES = 4096
PIPE_DRAIN_TIMEOUT_S = 1.0
MAX_ERROR_EXCERPT_CHARS = 500
# Strips CSI/OSC escape sequences and control characters except newline and tab.
ANSI_SEQUENCE_PATTERN = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
CONTROL_CHAR_PATTERN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


class CommandTimeoutError(TunnelStartError):
    """Raised when a command exceeds its timeout; carries the capped output captured so far."""

    def __init__(self, argv0: str, timeout_s: float, stdout: str, stderr: str):
        super().__init__(f"{argv0} timed out after {timeout_s:g}s")
        self.timeout_s = timeout_s
        self.stdout = stdout
        self.stderr = stderr


def sanitize_output(text: str) -> str:
    cleaned = CONTROL_CHAR_PATTERN.sub("", ANSI_SEQUENCE_PATTERN.sub("", text)).strip()
    return cleaned[:MAX_ERROR_EXCERPT_CHARS]


async def _read_capped(stream: asyncio.StreamReader, sink: bytearray) -> None:
    # Keeps reading past the cap so the child never blocks on a full pipe.
    while chunk := await stream.read(PIPE_READ_CHUNK_BYTES):
        room = MAX_CAPTURED_OUTPUT_BYTES - len(sink)
        if room > 0:
            sink.extend(chunk[:room])


class StreamingChild(Protocol):
    async def read_stderr_line(self) -> str | None: ...

    def terminate(self) -> None: ...

    async def wait(self) -> int | None: ...


class CommandRunner(Protocol):
    async def run(self, argv: Sequence[str], timeout_s: float) -> CommandResult: ...

    async def spawn(self, argv: Sequence[str]) -> StreamingChild: ...


class _AsyncioStreamingChild:
    def __init__(self, process: asyncio.subprocess.Process):
        self._process = process

    async def read_stderr_line(self) -> str | None:
        line = await self._process.stderr.readline()
        return line.decode("utf-8", errors="replace") if line else None

    def terminate(self) -> None:
        try:
            os.killpg(self._process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    async def wait(self) -> int | None:
        return await self._process.wait()


class AsyncioCommandRunner:
    async def run(self, argv: Sequence[str], timeout_s: float) -> CommandResult:
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as exc:
            raise TunnelUnavailableError(f"{argv[0]} not found: {UNAVAILABLE_HINT}") from exc
        stdout_buffer, stderr_buffer = bytearray(), bytearray()
        readers = [
            asyncio.ensure_future(_read_capped(process.stdout, stdout_buffer)),
            asyncio.ensure_future(_read_capped(process.stderr, stderr_buffer)),
        ]
        try:
            await asyncio.wait_for(process.wait(), timeout_s)
            await asyncio.gather(*readers)
        except asyncio.TimeoutError as exc:
            process.kill()
            await process.wait()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.gather(*readers), PIPE_DRAIN_TIMEOUT_S)
            for reader in readers:
                reader.cancel()
            raise CommandTimeoutError(
                argv[0],
                timeout_s,
                stdout_buffer.decode("utf-8", "replace"),
                stderr_buffer.decode("utf-8", "replace"),
            ) from exc
        return CommandResult(
            process.returncode,
            stdout_buffer.decode("utf-8", "replace"),
            stderr_buffer.decode("utf-8", "replace"),
        )

    async def spawn(self, argv: Sequence[str]) -> StreamingChild:
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise TunnelUnavailableError(f"{argv[0]} not found: {UNAVAILABLE_HINT}") from exc
        return _AsyncioStreamingChild(process)


class TunnelProvider(Protocol):
    name: str

    async def start(self, local_port: int) -> str: ...

    async def stop(self) -> None: ...

    def client_ip_header(self) -> str: ...


def create_tunnel(
    cfg: TunnelConfig, runner: CommandRunner, default_ip_header: str
) -> TunnelProvider | None:
    if cfg.provider == "none":
        return None
    if cfg.provider == "tailscale":
        from .tailscale import TailscaleProvider

        return TailscaleProvider(cfg.tailscale, runner, default_ip_header)
    from .cloudflared import CloudflaredProvider

    return CloudflaredProvider(cfg.cloudflared, runner)
