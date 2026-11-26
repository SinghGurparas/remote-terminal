import ipaddress
from collections.abc import Iterable
from urllib.parse import urlsplit

from aiohttp import web

from .errors import InsecureTransportError, OriginForbiddenError

LOOPBACK_PEERS = frozenset({"127.0.0.1", "::1"})
FORWARDED_PROTO_HEADER = "X-Forwarded-Proto"
HTTPS_SCHEME = "https"
API_PATH_PREFIX = "/v1/"
HSTS_VALUE = "max-age=63072000"
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'none'"
)
COOKIE_ATTRIBUTES = "HttpOnly; Secure; SameSite=Strict; Path=/"


def client_ip(request: web.Request, header: str) -> str:
    peer = request.remote or ""
    if peer in LOOPBACK_PEERS:
        forwarded = request.headers.get(header, "")
        candidate = forwarded.split(",")[0].strip()
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            return peer
    return peer


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def check_origin(request: web.Request, allowed_origins: Iterable[str]) -> None:
    origin = request.headers.get("Origin")
    if not origin or origin not in set(allowed_origins):
        raise OriginForbiddenError("origin not allowed")


def require_https(request: web.Request, enabled: bool) -> None:
    if enabled and request.headers.get(FORWARDED_PROTO_HEADER, "").lower() != HTTPS_SCHEME:
        raise InsecureTransportError("https required")


@web.middleware
async def security_headers_middleware(request: web.Request, handler):
    try:
        response = await handler(request)
    except web.HTTPException as exc:
        _apply_security_headers(request, exc)
        raise
    _apply_security_headers(request, response)
    return response


def _apply_security_headers(request: web.Request, response: web.StreamResponse) -> None:
    response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Strict-Transport-Security"] = HSTS_VALUE
    if request.path.startswith(API_PATH_PREFIX):
        response.headers["Cache-Control"] = "no-store"


def set_cookie(resp: web.StreamResponse, name: str, value: str, max_age_s: int) -> None:
    resp.headers.add("Set-Cookie", f"{name}={value}; Max-Age={int(max_age_s)}; {COOKIE_ATTRIBUTES}")


def clear_cookie(resp: web.StreamResponse, name: str) -> None:
    resp.headers.add("Set-Cookie", f"{name}=; Max-Age=0; {COOKIE_ATTRIBUTES}")
