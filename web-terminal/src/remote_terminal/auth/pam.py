import ctypes
import ctypes.util
from concurrent.futures import ThreadPoolExecutor
import asyncio

from ..errors import PamUnavailableError

PAM_SUCCESS = 0
PAM_PROMPT_ECHO_OFF = 1
PAM_PROMPT_ECHO_ON = 2
PAM_ERROR_MSG = 3
PAM_TEXT_INFO = 4
PAM_CONV_ERR = 19
PAM_NO_FLAGS = 0
FALLBACK_LIBRARY_NAMES = ("libpam.so.0", "/usr/lib/libpam.dylib")
PAM_EXECUTOR_WORKERS = 1


class PamMessage(ctypes.Structure):
    _fields_ = [("msg_style", ctypes.c_int), ("msg", ctypes.c_char_p)]


class PamResponse(ctypes.Structure):
    # resp must be malloc-allocated: PAM free()s it.
    _fields_ = [("resp", ctypes.c_void_p), ("resp_retcode", ctypes.c_int)]


CONV_FUNC = ctypes.CFUNCTYPE(
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(ctypes.POINTER(PamMessage)),
    ctypes.POINTER(ctypes.POINTER(PamResponse)),
    ctypes.c_void_p,
)


class PamConv(ctypes.Structure):
    _fields_ = [("conv", CONV_FUNC), ("appdata_ptr", ctypes.c_void_p)]


def load_libpam() -> ctypes.CDLL:
    candidates = [ctypes.util.find_library("pam"), *FALLBACK_LIBRARY_NAMES]
    for name in filter(None, candidates):
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    raise PamUnavailableError("libpam could not be loaded")


def _load_libc() -> ctypes.CDLL:
    name = ctypes.util.find_library("c")
    if not name:
        raise PamUnavailableError("libc could not be located")
    return ctypes.CDLL(name)


class PamAuthenticator:
    def __init__(self, service: str, lib=None, libc=None):
        self._service = service.encode("utf-8")
        self._pam = lib if lib is not None else load_libpam()
        self._libc = libc if libc is not None else _load_libc()
        self._configure_signatures()
        self._executor = ThreadPoolExecutor(
            max_workers=PAM_EXECUTOR_WORKERS, thread_name_prefix="pam"
        )

    def _configure_signatures(self) -> None:
        libc, pam = self._libc, self._pam
        libc.calloc.restype = ctypes.c_void_p
        libc.calloc.argtypes = [ctypes.c_size_t, ctypes.c_size_t]
        libc.strdup.restype = ctypes.c_void_p
        libc.strdup.argtypes = [ctypes.c_char_p]
        libc.free.argtypes = [ctypes.c_void_p]
        pam.pam_start.restype = ctypes.c_int
        pam.pam_start.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.POINTER(PamConv),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        for name in ("pam_authenticate", "pam_acct_mgmt", "pam_end"):
            fn = getattr(pam, name)
            fn.restype = ctypes.c_int
            fn.argtypes = [ctypes.c_void_p, ctypes.c_int]

    def _make_conv(self, password: bytes):
        libc = self._libc

        def conv(num_msg, messages, responses, _appdata):
            count = int(num_msg)
            if count <= 0:
                return PAM_CONV_ERR
            raw = libc.calloc(count, ctypes.sizeof(PamResponse))
            if not raw:
                return PAM_CONV_ERR
            array = ctypes.cast(raw, ctypes.POINTER(PamResponse))
            for index in range(count):
                style = messages[index].contents.msg_style
                if style == PAM_PROMPT_ECHO_OFF:
                    duplicate = libc.strdup(password)
                    if not duplicate:
                        self._free_responses(array, index)
                        libc.free(raw)
                        responses[0] = None
                        return PAM_CONV_ERR
                    array[index].resp = duplicate
                elif style in (PAM_ERROR_MSG, PAM_TEXT_INFO):
                    continue
                else:
                    self._free_responses(array, index)
                    libc.free(raw)
                    responses[0] = None
                    return PAM_CONV_ERR
            responses[0] = array
            return PAM_SUCCESS

        return CONV_FUNC(conv)

    def _free_responses(self, array, upto: int) -> None:
        for index in range(upto):
            if array[index].resp:
                self._libc.free(array[index].resp)
                array[index].resp = None

    def authenticate(self, username: str, password: str) -> bool:
        if "\x00" in username or "\x00" in password:
            return False
        conv_callback = self._make_conv(password.encode("utf-8"))
        conv = PamConv(conv_callback, None)
        handle = ctypes.c_void_p()
        status = self._pam.pam_start(
            self._service, username.encode("utf-8"), ctypes.byref(conv), ctypes.byref(handle)
        )
        if status != PAM_SUCCESS:
            return False
        try:
            status = self._pam.pam_authenticate(handle, PAM_NO_FLAGS)
            if status == PAM_SUCCESS:
                status = self._pam.pam_acct_mgmt(handle, PAM_NO_FLAGS)
        finally:
            self._pam.pam_end(handle, status)
        return status == PAM_SUCCESS

    async def authenticate_async(self, username: str, password: str) -> bool:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._executor, self.authenticate, username, password
        )
