from ..config import InhibitConfig
from .base import ProcessInhibitor, SubprocessRunner

SYSTEMD_INHIBIT_BINARY = "systemd-inhibit"


class SystemdInhibitor(ProcessInhibitor):
    """The inhibited command is `tail --pid`, which exits when the server dies,
    so a SIGKILLed server cannot leave a lingering inhibitor lock."""

    name = "systemd-inhibit"

    def __init__(
        self, runner: SubprocessRunner, what: str, who: str, why: str, server_pid: int
    ):
        super().__init__(
            runner,
            [
                SYSTEMD_INHIBIT_BINARY,
                f"--what={what}",
                f"--who={who}",
                f"--why={why}",
                "--mode=block",
                "tail",
                f"--pid={server_pid}",
                "-f",
                "/dev/null",
            ],
        )


def systemd_inhibitor(
    runner: SubprocessRunner, cfg: InhibitConfig, server_pid: int
) -> SystemdInhibitor:
    return SystemdInhibitor(runner, cfg.linux_what, cfg.linux_who, cfg.linux_why, server_pid)
