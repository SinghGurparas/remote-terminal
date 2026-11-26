import asyncio
import contextlib
import logging
import re

from ..config import CloudflaredConfig
from ..errors import TunnelStartError
from ..logging_setup import log_event
from .base import LOOPBACK_URL_TEMPLATE, CommandRunner, StreamingChild

LOGGER = logging.getLogger(__name__)
PUBLIC_URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
CLIENT_IP_HEADER = "CF-Connecting-IP"
EDGE_ACK_KEY = "tunnel.cloudflared.accept_edge_tls_termination"


class CloudflaredProvider:
    name = "cloudflared"

    def __init__(self, cfg: CloudflaredConfig, runner: CommandRunner):
        self._cfg = cfg
        self._runner = runner
        self._child: StreamingChild | None = None
        self._drain_task: asyncio.Task | None = None

    def client_ip_header(self) -> str:
        return CLIENT_IP_HEADER

    async def _await_public_url(self, child: StreamingChild) -> str:
        while (line := await child.read_stderr_line()) is not None:
            match = PUBLIC_URL_PATTERN.search(line)
            if match:
                return match.group(0)
        raise TunnelStartError("cloudflared exited before publishing a URL")

    async def _drain(self, child: StreamingChild) -> None:
        # Unread stderr would eventually fill the pipe and stall cloudflared.
        while await child.read_stderr_line() is not None:
            pass

    async def start(self, local_port: int) -> str:
        if not self._cfg.accept_edge_tls_termination:
            raise TunnelStartError(
                f"cloudflared terminates TLS at Cloudflare's edge (Cloudflare can read "
                f"the password and terminal stream); set {EDGE_ACK_KEY}=true to accept"
            )
        child = await self._runner.spawn(
            [
                self._cfg.binary,
                "tunnel",
                "--no-autoupdate",
                "--url",
                LOOPBACK_URL_TEMPLATE.format(port=local_port),
            ]
        )
        self._child = child
        try:
            url = await asyncio.wait_for(
                self._await_public_url(child), self._cfg.startup_timeout_s
            )
        except (asyncio.TimeoutError, TunnelStartError) as exc:
            await self.stop()
            if isinstance(exc, TunnelStartError):
                raise
            raise TunnelStartError("cloudflared did not publish a URL in time") from exc
        self._drain_task = asyncio.create_task(self._drain(child))
        log_event(LOGGER, logging.INFO, "tunnel.start", provider=self.name)
        return f"{url}/"

    async def stop(self) -> None:
        child, self._child = self._child, None
        task, self._drain_task = self._drain_task, None
        if child is not None:
            child.terminate()
            await child.wait()
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        log_event(LOGGER, logging.INFO, "tunnel.stop", provider=self.name)
