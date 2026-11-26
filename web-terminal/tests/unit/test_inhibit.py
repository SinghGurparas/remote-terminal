import os

import pytest

from conftest import replace_section
from fakes import FakeInhibitBackend, FakeRunner
from remote_terminal.errors import InhibitError
from remote_terminal.inhibit.base import NullInhibitor, RefCountedInhibitor, create_inhibitor


async def test_refcount_transitions():
    backend = FakeInhibitBackend()
    inhibitor = RefCountedInhibitor(backend)
    await inhibitor.acquire()
    await inhibitor.acquire()
    assert (backend.starts, inhibitor.count) == (1, 2)
    await inhibitor.release()
    assert backend.stops == 0
    await inhibitor.release()
    assert backend.stops == 1


async def test_release_never_negative():
    backend = FakeInhibitBackend()
    inhibitor = RefCountedInhibitor(backend)
    await inhibitor.release()
    assert inhibitor.count == 0
    assert backend.stops == 0


async def test_macos_argv(cfg):
    runner = FakeRunner()
    inhibitor = create_inhibitor(cfg.inhibit, "darwin", runner)
    await inhibitor.acquire()
    assert runner.spawned == [["caffeinate", "-i", "-s", "-w", str(os.getpid())]]
    assert isinstance(runner.spawned[0], list)
    await inhibitor.release()
    assert runner.children[0].terminated


async def test_linux_argv(cfg):
    runner = FakeRunner()
    inhibitor = create_inhibitor(cfg.inhibit, "linux", runner)
    await inhibitor.acquire()
    assert runner.spawned == [
        [
            "systemd-inhibit",
            "--what=sleep:idle",
            "--who=remote-terminal",
            "--why=Remote terminal session active",
            "--mode=block",
            "tail",
            f"--pid={os.getpid()}",
            "-f",
            "/dev/null",
        ]
    ]


def test_disabled_returns_null_backend(cfg):
    disabled = replace_section(cfg, "inhibit", enabled=False)
    inhibitor = create_inhibitor(disabled.inhibit, "darwin", FakeRunner())
    assert isinstance(inhibitor._backend, NullInhibitor)


def test_unsupported_platform(cfg):
    with pytest.raises(InhibitError):
        create_inhibitor(cfg.inhibit, "win32", FakeRunner())
