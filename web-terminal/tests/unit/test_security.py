from unittest import mock

import pytest
from aiohttp.test_utils import make_mocked_request
from aiohttp import web

from remote_terminal.errors import InsecureTransportError, OriginForbiddenError
from remote_terminal.security import (
    CONTENT_SECURITY_POLICY,
    check_origin,
    clear_cookie,
    client_ip,
    require_https,
    security_headers_middleware,
    set_cookie,
)

ALLOWED = ["https://rt.test"]


def request(headers=None, peername=("127.0.0.1", 1)):
    transport = mock.Mock()
    transport.get_extra_info.side_effect = lambda name, default=None: (
        peername if name == "peername" else default
    )
    return make_mocked_request("GET", "/v1/x", headers=headers or {}, transport=transport)


def test_origin_match_mismatch_missing():
    check_origin(request({"Origin": "https://rt.test"}), ALLOWED)
    with pytest.raises(OriginForbiddenError):
        check_origin(request({"Origin": "https://evil.test"}), ALLOWED)
    with pytest.raises(OriginForbiddenError):
        check_origin(request(), ALLOWED)


def test_client_ip_trusts_header_only_from_loopback():
    headers = {"X-Forwarded-For": "9.9.9.9"}
    assert client_ip(request(headers), "X-Forwarded-For") == "9.9.9.9"
    remote = request(headers, peername=("8.8.8.8", 1))
    assert client_ip(remote, "X-Forwarded-For") == "8.8.8.8"
    assert client_ip(request({"X-Forwarded-For": "garbage"}), "X-Forwarded-For") == "127.0.0.1"


def test_require_https():
    require_https(request({"X-Forwarded-Proto": "https"}), True)
    require_https(request(), False)
    with pytest.raises(InsecureTransportError):
        require_https(request(), True)


def test_cookie_attributes_exact():
    response = web.Response()
    set_cookie(response, "__Host-x", "v", 60)
    assert response.headers["Set-Cookie"] == "__Host-x=v; Max-Age=60; HttpOnly; Secure; SameSite=Strict; Path=/"
    assert "Domain" not in response.headers["Set-Cookie"]
    cleared = web.Response()
    clear_cookie(cleared, "__Host-x")
    assert "Max-Age=0" in cleared.headers["Set-Cookie"]


async def test_security_headers_applied():
    async def handler(_request):
        return web.Response()

    response = await security_headers_middleware(request(), handler)
    assert response.headers["Content-Security-Policy"] == CONTENT_SECURITY_POLICY
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Cache-Control"] == "no-store"
