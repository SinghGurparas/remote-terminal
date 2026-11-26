import ctypes

import pytest

from fakes import FakeLibc, FakeLibPam
from remote_terminal.auth import pam as pam_module
from remote_terminal.auth.pam import (
    PAM_CONV_ERR,
    PAM_PROMPT_ECHO_OFF,
    PAM_PROMPT_ECHO_ON,
    PAM_TEXT_INFO,
    PamAuthenticator,
    PamMessage,
    PamResponse,
)
from remote_terminal.errors import PamUnavailableError

SERVICE = "login"
PASSWORD = "s3cret-pass"
POINTER_SIZE = ctypes.sizeof(ctypes.c_void_p)


def build(styles=(PAM_PROMPT_ECHO_OFF,), expected=PASSWORD):
    libc = FakeLibc()
    lib = FakeLibPam(libc, expected.encode(), styles)
    return PamAuthenticator(SERVICE, lib=lib, libc=libc), lib, libc


def test_success_path_calls_account_management_and_pam_end():
    auth, lib, _ = build()
    assert auth.authenticate("u", PASSWORD) is True
    assert lib.acct_mgmt_calls == 1
    assert lib.ended == 1


def test_wrong_password_returns_false_and_ends():
    auth, lib, _ = build()
    assert auth.authenticate("u", "wrong") is False
    assert lib.ended == 1
    assert lib.acct_mgmt_calls == 0


def test_text_info_prompt_ignored():
    auth, _, _ = build(styles=(PAM_TEXT_INFO, PAM_PROMPT_ECHO_OFF))
    assert auth.authenticate("u", PASSWORD) is True


def test_echo_on_prompt_fails_and_frees_memory():
    auth, lib, libc = build(styles=(PAM_PROMPT_ECHO_OFF, PAM_PROMPT_ECHO_ON))
    assert auth.authenticate("u", PASSWORD) is False
    assert lib.last_end_status == PAM_CONV_ERR
    assert libc.allocated == libc.freed


def test_nul_byte_rejected_without_calling_pam():
    auth, lib, _ = build()
    assert auth.authenticate("u", "pa\x00ss") is False
    assert lib.ended == 0


def test_missing_library_raises(monkeypatch):
    monkeypatch.setattr(pam_module.ctypes.util, "find_library", lambda name: None)
    monkeypatch.setattr(pam_module, "FALLBACK_LIBRARY_NAMES", ("libdoesnotexist.so.99",))
    with pytest.raises(PamUnavailableError):
        pam_module.load_libpam()


def test_struct_sizes_match_c_abi():
    assert ctypes.sizeof(PamMessage) == 2 * POINTER_SIZE
    assert ctypes.sizeof(PamResponse) == 2 * POINTER_SIZE


def test_real_pam_wrong_password_returns_false():
    try:
        real = PamAuthenticator(SERVICE)
    except PamUnavailableError:
        pytest.skip("libpam not available")
    import getpass
    import secrets

    assert real.authenticate(getpass.getuser(), secrets.token_urlsafe(16)) is False
