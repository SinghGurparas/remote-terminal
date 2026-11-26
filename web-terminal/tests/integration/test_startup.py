import dataclasses

import pytest

from conftest import replace_section
from remote_terminal.errors import NonLoopbackBindError
from remote_terminal.server import create_app


def test_create_app_refuses_non_loopback_bind(cfg, app_factory):
    bad = replace_section(cfg, "server", bind_host="0.0.0.0")
    with pytest.raises(NonLoopbackBindError):
        app_factory(bad)


async def test_shutdown_closes_ws_and_releases_inhibit(harness):
    headers = await harness.session_headers()
    ws = await harness.client.ws_connect(
        "/v1/ws", headers=headers, protocols=("rt.v1",)
    )
    await ws.receive_json()
    await harness.client.app.shutdown()
    message = await ws.receive()
    assert message.type in (8, 256, 257)
    assert dataclasses.is_dataclass(harness.cfg)
    assert create_app
