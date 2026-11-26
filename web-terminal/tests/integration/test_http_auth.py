from conftest import replace_section
from harness import BASE_HEADERS, JSON_HEADERS

PRE_COOKIE_ATTRS = "HttpOnly; Secure; SameSite=Strict; Path=/"


async def test_health_needs_no_auth_or_headers(harness):
    response = await harness.client.get("/v1/health")
    assert response.status == 200
    assert await response.json() == {"status": "ok", "protocol": 1}


async def test_missing_forwarded_proto_rejected(harness):
    response = await harness.client.get("/v1/session")
    assert response.status == 400
    assert (await response.json())["error"] == "insecure_transport"


async def test_token_exchange_ok_sets_preauth_cookie(harness):
    response = await harness.exchange_token()
    assert response.status == 200
    assert await response.json() == {"username": "tester", "totp_required": False}
    header = response.headers["Set-Cookie"]
    assert header.startswith("__Host-rt_pre=")
    assert PRE_COOKIE_ATTRS in header and "Domain" not in header


async def test_token_is_single_use(harness):
    token = harness.stack.tokens.issue()
    first = await harness.client.post("/v1/auth/token", json={"token": token}, headers=JSON_HEADERS)
    second = await harness.client.post("/v1/auth/token", json={"token": token}, headers=JSON_HEADERS)
    assert (first.status, second.status) == (200, 401)
    assert (await second.json())["error"] == "invalid_token"


async def test_invalid_token_then_rate_limited(harness):
    statuses = []
    for _ in range(4):
        response = await harness.client.post(
            "/v1/auth/token", json={"token": "wrong"}, headers=JSON_HEADERS
        )
        statuses.append(response.status)
        harness.stack.clock.advance(harness.cfg.auth.rate_limit.backoff_max_s)
    assert statuses[:3] == [401, 401, 401]
    assert statuses[3] == 429
    assert "Retry-After" in response.headers


async def test_login_requires_preauth_cookie(harness):
    response = await harness.client.post(
        "/v1/auth/login", json={"password": "x"}, headers=JSON_HEADERS
    )
    assert response.status == 401
    assert (await response.json())["error"] == "preauth_required"


async def test_login_success_sets_session_cookie(harness):
    response = await harness.login()
    assert response.status == 200
    cookies = response.headers.getall("Set-Cookie")
    session_cookie = next(c for c in cookies if c.startswith("__Host-rt_session="))
    assert PRE_COOKIE_ATTRS in session_cookie
    assert any(c.startswith("__Host-rt_pre=;") for c in cookies)
    body = await response.json()
    assert body["username"] == "tester"
    assert "password" not in body


async def test_bad_password_and_bad_totp_share_identical_body(app_factory, aiohttp_client, cfg):
    from remote_terminal.auth.totp import TotpVerifier, generate_secret

    totp_cfg = replace_section(cfg, "auth", require_totp="always")
    stack = app_factory(totp_cfg, totp=TotpVerifier(generate_secret(), 6, 30, 1, lambda: 1_000_000.0))
    from harness import Harness

    harness = Harness(await aiohttp_client(stack.app), stack)
    bad_password = await harness.login(password="nope", extra={"totp": "000000"})
    stack.clock.advance(totp_cfg.auth.rate_limit.backoff_max_s)
    bad_totp = await harness.login(extra={"totp": "000000"})
    assert bad_password.status == bad_totp.status == 401
    assert await bad_password.json() == await bad_totp.json()


async def test_lockout_returns_429_with_retry_after(harness):
    pre = await harness.exchange_token()
    headers = {
        **JSON_HEADERS,
        **harness.cookie_header(pre, harness.cfg.session.preauth_cookie_name),
    }
    for _ in range(3):
        failed = await harness.client.post("/v1/auth/login", json={"password": "wrong"}, headers=headers)
        assert failed.status == 401
        harness.stack.clock.advance(harness.cfg.auth.rate_limit.backoff_max_s)
    blocked = await harness.client.post("/v1/auth/login", json={"password": "wrong"}, headers=headers)
    assert blocked.status == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert (await blocked.json())["error"] == "rate_limited"


async def test_second_login_while_session_active_is_409(harness):
    assert (await harness.login()).status == 200
    second = await harness.login()
    assert second.status == 409
    assert (await second.json())["error"] == "session_active"


async def test_session_info_and_logout(harness):
    headers = await harness.session_headers()
    info = await harness.client.get("/v1/session", headers=headers)
    assert info.status == 200
    assert (await info.json())["username"] == "tester"
    logout = await harness.client.post(
        "/v1/auth/logout", headers={**headers, "Content-Type": "application/json"}
    )
    assert logout.status == 204
    again = await harness.client.get("/v1/session", headers=headers)
    assert again.status == 401


async def test_unsupported_media_type(harness):
    response = await harness.client.post(
        "/v1/auth/token", data="token=x", headers={**BASE_HEADERS, "Content-Type": "text/plain"}
    )
    assert response.status == 415


async def test_oversized_body_rejected(harness):
    big = "a" * (harness.cfg.server.max_request_body_bytes + 10)
    response = await harness.client.post("/v1/auth/token", json={"token": big}, headers=JSON_HEADERS)
    assert response.status == 413


async def test_post_requires_allowed_origin(harness):
    headers = {**JSON_HEADERS, "Origin": "https://evil.test"}
    response = await harness.client.post("/v1/auth/token", json={"token": "x"}, headers=headers)
    assert response.status == 403


async def test_security_headers_present(harness):
    response = await harness.client.get("/v1/health")
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    assert response.headers["Cache-Control"] == "no-store"


async def test_static_serves_index_and_blocks_traversal(harness):
    index = await harness.client.get("/", headers=BASE_HEADERS)
    assert index.status == 200
    escape = await harness.client.get("/static/..%2f..%2fpyproject.toml", headers=BASE_HEADERS)
    assert escape.status == 404


async def test_password_and_token_never_logged(harness, caplog):
    secret_password = "pw-unique-7c1e"
    caplog.set_level("DEBUG", logger="remote_terminal")
    token = harness.stack.tokens.issue()
    await harness.client.post("/v1/auth/token", json={"token": token}, headers=JSON_HEADERS)
    pre = await harness.exchange_token()
    cookie = harness.cookie_header(pre, harness.cfg.session.preauth_cookie_name)
    await harness.client.post(
        "/v1/auth/login", json={"password": secret_password}, headers={**JSON_HEADERS, **cookie}
    )
    dumped = caplog.text + " ".join(str(record.__dict__) for record in caplog.records)
    assert secret_password not in dumped
    assert token not in dumped
