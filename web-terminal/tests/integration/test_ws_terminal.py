import asyncio
import pytest
from aiohttp import WSServerHandshakeError

from conftest import replace_section
from harness import BASE_HEADERS

WS_PATH = "/v1/ws"
SUBPROTOCOL = "rt.v1"
TIMEOUT_S = 5


async def connect(harness, headers):
    return await harness.client.ws_connect(WS_PATH, headers=headers, protocols=(SUBPROTOCOL,))


async def read_ready(ws):
    message = await asyncio.wait_for(ws.receive_json(), TIMEOUT_S)
    assert message["type"] == "ready"
    return message


async def read_until(ws, needle: bytes) -> bytes:
    collected = b""
    while needle not in collected:
        message = await asyncio.wait_for(ws.receive(), TIMEOUT_S)
        if message.type == 2:
            collected += message.data
        elif message.type in (8, 256, 257):
            break
    return collected


async def wait_for(predicate, timeout_s=TIMEOUT_S):
    deadline = asyncio.get_running_loop().time() + timeout_s
    while not predicate():
        assert asyncio.get_running_loop().time() < deadline, "condition not met"
        await asyncio.sleep(0.02)


async def test_login_ws_echo(harness):
    headers = await harness.session_headers()
    ws = await connect(harness, headers)
    ready = await read_ready(ws)
    assert ready["protocol"] == 1
    await ws.send_bytes(b"echo hi-$((20+22))\n")
    assert b"hi-42" in await read_until(ws, b"hi-42")
    await ws.close()


async def test_ws_without_auth_is_401(harness):
    response = await harness.client.get(WS_PATH, headers=BASE_HEADERS)
    assert response.status == 401


async def test_ws_bad_origin_is_403(harness):
    headers = await harness.session_headers()
    response = await harness.client.get(WS_PATH, headers={**headers, "Origin": "https://evil.test"})
    assert response.status == 403


async def test_ws_requires_upgrade(harness):
    headers = await harness.session_headers()
    response = await harness.client.get(WS_PATH, headers=headers)
    assert response.status == 426


async def test_resize_reflected(harness):
    ws = await connect(harness, await harness.session_headers())
    await read_ready(ws)
    await ws.send_json({"type": "resize", "cols": 101, "rows": 33})
    await ws.send_bytes(b"stty size\n")
    assert b"33 101" in await read_until(ws, b"33 101")
    await ws.close()


async def test_invalid_control_message_returns_error_frame(harness):
    ws = await connect(harness, await harness.session_headers())
    await read_ready(ws)
    await ws.send_json({"type": "resize", "cols": "wide", "rows": 3})
    message = await asyncio.wait_for(ws.receive_json(), TIMEOUT_S)
    assert message == {"type": "error", "code": "invalid_message", "message": "unsupported control message"}
    await ws.send_json({"type": "ping"})
    assert (await asyncio.wait_for(ws.receive_json(), TIMEOUT_S))["type"] == "pong"
    await ws.close()


async def test_oversized_message_closes_1009(harness):
    ws = await connect(harness, await harness.session_headers())
    await read_ready(ws)
    await ws.send_bytes(b"x" * (harness.cfg.server.max_ws_message_bytes + 1))
    while True:
        message = await asyncio.wait_for(ws.receive(), TIMEOUT_S)
        if message.type in (8, 256, 257):
            break
    assert ws.close_code == 1009


async def test_disconnect_kills_pty_and_releases_inhibitor(harness):
    ws = await connect(harness, await harness.session_headers())
    await read_ready(ws)
    await wait_for(lambda: harness.stack.inhibitor.count == 1)
    await ws.close()
    await wait_for(lambda: harness.stack.inhibitor.count == 0)
    assert harness.stack.backend.stops == 1
    assert not harness.stack.sessions.has_active()


async def test_shell_exit_sends_exit_frame(harness):
    ws = await connect(harness, await harness.session_headers())
    await read_ready(ws)
    await ws.send_bytes(b"exit 3\n")
    exit_frame = None
    while exit_frame is None:
        message = await asyncio.wait_for(ws.receive(), TIMEOUT_S)
        assert message.type != 8, "closed before exit frame"
        if message.type == 1:
            exit_frame = message.json()
    assert exit_frame == {"type": "exit", "code": 3, "signal": None}


async def test_idle_timeout_closes_1008(harness):
    ws = await connect(harness, await harness.session_headers())
    await read_ready(ws)
    harness.stack.clock.advance(harness.cfg.session.idle_timeout_s + 1)
    while True:
        message = await asyncio.wait_for(ws.receive(), TIMEOUT_S)
        if message.type in (8, 256, 257):
            break
    assert ws.close_code == 1008


async def test_second_ws_is_409(harness):
    headers = await harness.session_headers()
    first = await connect(harness, headers)
    await read_ready(first)
    with pytest.raises(WSServerHandshakeError) as rejected:
        await connect(harness, headers)
    assert rejected.value.status == 409
    await first.close()


async def test_backpressure_pauses_reader(app_factory, aiohttp_client, cfg):
    from harness import Harness

    small = replace_section(cfg, "terminal", output_queue_max_chunks=2, read_chunk_bytes=64)
    stack = app_factory(small)
    harness = Harness(await aiohttp_client(stack.app), stack)
    ws = await connect(harness, await harness.session_headers())
    await read_ready(ws)
    await ws.send_bytes(b"yes | head -c 200000\n")
    assert len(await read_until(ws, b"y\r\ny\r\ny\r\n")) > 0
    await ws.send_bytes(b"echo done-$((1+1))\n")
    assert b"done-2" in await read_until(ws, b"done-2")
    await ws.close()
