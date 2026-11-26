import asyncio
import ctypes
import ctypes.util

from remote_terminal.auth.pam import PAM_PROMPT_ECHO_OFF, PAM_SUCCESS, PamMessage, PamResponse
from remote_terminal.tunnel.base import CommandResult

AUTH_FAILURE_RC = 7
TEST_ORIGIN = "https://rt.test"


class FakeClock:
    def __init__(self, start: float = 1000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeChild:
    def __init__(self, pid: int = 4242):
        self.pid = pid
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True

    async def wait(self) -> int | None:
        return 0


class FakeRunner:
    """Records argv lists passed to spawn() for the sleep-inhibit backends."""

    def __init__(self):
        self.spawned: list[list[str]] = []
        self.children: list[FakeChild] = []

    async def spawn(self, argv):
        self.spawned.append(argv)
        child = FakeChild()
        self.children.append(child)
        return child


class FakeInhibitBackend:
    name = "fake"

    def __init__(self):
        self.starts = 0
        self.stops = 0

    async def start(self) -> None:
        self.starts += 1

    async def stop(self) -> None:
        self.stops += 1


class FakeStreamingChild:
    def __init__(self, stderr_lines: list[str], hang_after: bool = False):
        self._lines = asyncio.Queue()
        for line in stderr_lines:
            self._lines.put_nowait(line)
        if not hang_after:
            self._lines.put_nowait(None)
        self.terminated = False

    async def read_stderr_line(self):
        return await self._lines.get()

    def terminate(self) -> None:
        self.terminated = True

    async def wait(self):
        return 0


class FakeCommandRunner:
    def __init__(self, results: list[CommandResult | Exception] | None = None, child=None):
        self.results = list(results or [])
        self.child = child
        self.run_calls: list[list[str]] = []
        self.spawn_calls: list[list[str]] = []

    async def run(self, argv, timeout_s):
        self.run_calls.append(list(argv))
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def spawn(self, argv):
        self.spawn_calls.append(list(argv))
        return self.child


class FakeLibc:
    """Real allocator with call counters so tests can assert PAM response memory is freed."""

    def __init__(self):
        real = ctypes.CDLL(ctypes.util.find_library("c"))
        real.calloc.restype = ctypes.c_void_p
        real.calloc.argtypes = [ctypes.c_size_t, ctypes.c_size_t]
        real.strdup.restype = ctypes.c_void_p
        real.strdup.argtypes = [ctypes.c_char_p]
        real.free.argtypes = [ctypes.c_void_p]
        self.allocated = 0
        self.freed = 0

        def calloc(count, size):
            self.allocated += 1
            return real.calloc(count, size)

        def strdup(value):
            self.allocated += 1
            return real.strdup(value)

        def free(pointer):
            self.freed += 1
            real.free(pointer)

        self.calloc, self.strdup, self.free = calloc, strdup, free
        self._real_free = real.free


class FakeLibPam:
    """Drives the registered conversation callback the way libpam does."""

    def __init__(self, libc: FakeLibc, expected_password: bytes, prompt_styles=(PAM_PROMPT_ECHO_OFF,)):
        self._libc = libc
        self._expected = expected_password
        self._styles = prompt_styles
        self.ended = 0
        self.last_end_status = None
        self.acct_mgmt_calls = 0
        self._conv = None

        def pam_start(service, user, conv_ref, handle_ref):
            self._conv = conv_ref._obj
            handle_ref._obj.value = 1
            return PAM_SUCCESS

        def pam_authenticate(handle, flags):
            count = len(self._styles)
            messages = (ctypes.POINTER(PamMessage) * count)()
            keep = []
            for index, style in enumerate(self._styles):
                message = PamMessage(style, b"Password:")
                keep.append(message)
                messages[index] = ctypes.pointer(message)
            responses = ctypes.POINTER(PamResponse)()
            status = self._conv.conv(count, messages, ctypes.byref(responses), None)
            if status != PAM_SUCCESS:
                return status
            matched = True
            for index in range(count):
                pointer = responses[index].resp
                if pointer:
                    matched = ctypes.string_at(pointer) == self._expected
                    self._libc._real_free(pointer)
            self._libc._real_free(ctypes.cast(responses, ctypes.c_void_p))
            return PAM_SUCCESS if matched else AUTH_FAILURE_RC

        def pam_acct_mgmt(handle, flags):
            self.acct_mgmt_calls += 1
            return PAM_SUCCESS

        def pam_end(handle, status):
            self.ended += 1
            self.last_end_status = status
            return PAM_SUCCESS

        self.pam_start = pam_start
        self.pam_authenticate = pam_authenticate
        self.pam_acct_mgmt = pam_acct_mgmt
        self.pam_end = pam_end


class FakeAuthenticator:
    def __init__(self, password: str = "correct-horse"):
        self.password = password
        self.calls = 0

    async def authenticate_async(self, username: str, password: str) -> bool:
        self.calls += 1
        return password == self.password
