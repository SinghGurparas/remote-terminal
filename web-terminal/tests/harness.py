from fakes import TEST_ORIGIN, FakeAuthenticator

BASE_HEADERS = {"Origin": TEST_ORIGIN, "X-Forwarded-Proto": "https"}
JSON_HEADERS = {**BASE_HEADERS, "Content-Type": "application/json"}


class Harness:
    def __init__(self, client, stack):
        self.client = client
        self.stack = stack
        self.cfg = stack.cfg

    def cookie_header(self, response, name: str) -> dict:
        return {"Cookie": f"{name}={response.cookies[name].value}"}

    async def exchange_token(self):
        token = self.stack.tokens.issue()
        return await self.client.post("/v1/auth/token", json={"token": token}, headers=JSON_HEADERS)

    async def login(self, password: str = FakeAuthenticator().password, extra=None):
        pre = await self.exchange_token()
        assert pre.status == 200
        headers = {**JSON_HEADERS, **self.cookie_header(pre, self.cfg.session.preauth_cookie_name)}
        body = {"password": password, **(extra or {})}
        return await self.client.post("/v1/auth/login", json=body, headers=headers)

    async def session_headers(self) -> dict:
        response = await self.login()
        assert response.status == 200
        return {
            **BASE_HEADERS,
            **self.cookie_header(response, self.cfg.session.cookie_name),
        }
