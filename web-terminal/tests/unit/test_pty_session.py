import asyncio
import os

import pytest

from conftest import replace_section
from remote_terminal.terminal.pty_session import PtySession, build_child_env, clamp_dimensions

USER = "tester"
TIMEOUT_S = 5


def terminal_cfg(cfg, shell_args):
    return replace_section(cfg, "terminal", shell="/bin/sh", shell_args=shell_args).terminal


async def read_until(pty, needle: bytes) -> bytes:
    collected = b""

    async def consume():
        nonlocal collected
        async for chunk in pty.output():
            collected += chunk
            if needle in collected:
                return

    await asyncio.wait_for(consume(), TIMEOUT_S)
    return collected


def test_child_env_strips_secrets_and_sets_identity(cfg):
    environ = {"PATH": "/bin", "AWS_SECRET_ACCESS_KEY": "x", "HOME": "/home/t", "LANG": "C"}
    env = build_child_env(cfg.terminal, USER, environ)
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert env["HOME"] == "/home/t"
    assert env["USER"] == env["LOGNAME"] == USER
    assert env["TERM"] == cfg.terminal.term
    assert env["PATH"] == "/bin"
    assert env["SHELL"]


def test_clamp_dimensions(cfg):
    terminal = cfg.terminal
    assert clamp_dimensions(terminal, 1, 1) == (terminal.min_cols, terminal.min_rows)
    assert clamp_dimensions(terminal, 10**6, 10**6) == (terminal.max_cols, terminal.max_rows)


async def test_spawn_echo_and_exit(cfg):
    pty = await PtySession.spawn(terminal_cfg(cfg, ["-c", "echo hello-pty"]), 80, 24, USER)
    try:
        assert b"hello-pty" in await read_until(pty, b"hello-pty")
        code, sig = await asyncio.wait_for(pty.wait_exit(), TIMEOUT_S)
        assert (code, sig) == (0, None)
    finally:
        await pty.close()


async def test_resize_reflected_by_stty(cfg):
    pty = await PtySession.spawn(terminal_cfg(cfg, []), 80, 24, USER)
    try:
        pty.resize(100, 40)
        pty.write(b"stty size\n")
        assert b"40 100" in await read_until(pty, b"40 100")
    finally:
        await pty.close()


async def test_close_kills_group_and_is_idempotent(cfg):
    pty = await PtySession.spawn(terminal_cfg(cfg, ["-c", "sleep 60 & sleep 60"]), 80, 24, USER)
    pid = pty.pid
    await pty.close()
    await pty.close()
    with pytest.raises(ProcessLookupError):
        os.killpg(pid, 0)
