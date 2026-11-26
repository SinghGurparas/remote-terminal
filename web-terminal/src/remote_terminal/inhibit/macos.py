from ..config import InhibitConfig
from .base import ProcessInhibitor, SubprocessRunner

CAFFEINATE_BINARY = "caffeinate"


class CaffeinateInhibitor(ProcessInhibitor):
    """caffeinate -w exits by itself if the server dies, so it cannot leak."""

    name = "caffeinate"

    def __init__(self, runner: SubprocessRunner, flags: list[str], server_pid: int):
        super().__init__(runner, [CAFFEINATE_BINARY, *flags, "-w", str(server_pid)])


def caffeinate_inhibitor(
    runner: SubprocessRunner, cfg: InhibitConfig, server_pid: int
) -> CaffeinateInhibitor:
    return CaffeinateInhibitor(runner, cfg.macos_caffeinate_flags, server_pid)
