# remote-terminal

Phone-friendly web terminal for your own login shell. Python 3.11+ (3.14/3.13
preferred) and aiohttp, authenticated against the OS account through PAM. The
server binds to loopback only and is reached through a tunnel.

## Install

```bash
./bootstrap.sh          # add --dev for test dependencies
./start.sh              # prints a one-time URL; also: ./start.sh status | stop
```

`bootstrap.sh` never uses sudo. It prefers Python 3.14, 3.13, 3.12, 3.11 and
only then `python3` (3.15 may lack wheels). It installs from
`requirements.lock` with `--require-hashes --only-binary=:all:`, so it fails
closed if a wheel is missing or a hash differs. Vendored xterm.js assets are
verified against `web/vendor/SHA256SUMS` (xterm 6.0.0, addon-fit 0.11.0, from
the npm registry; the tarball integrity matched the registry's sha512).

Regenerate locks after changing `requirements*.in`:
`pip-compile --generate-hashes --allow-unsafe --strip-extras -o requirements.lock requirements.in`
(same for the dev file), then rerun the tests.

## Usage

1. Default provider is Tailscale: install Tailscale on the host and phone, then
   `./start.sh`. The server runs `tailscale serve --bg --https=8443 ...` (a
   non-default port, so an existing 443 serve is untouched) and prints
   `https://<host>.<tailnet>.ts.net:8443/#t=<one-time-token>`.
2. Open the URL on the phone. The token is in the URL fragment (never sent to
   servers, proxies or Referer) and the page removes it from history.
3. Sign in with your OS password. The username is fixed server-side.

Override settings without editing defaults:
`RT_CONFIG_OVERRIDE=/path/override.toml ./start.sh`.

### Cloudflare quick tunnel (opt-in, weaker)

Set `tunnel.provider = "cloudflared"` and
`tunnel.cloudflared.accept_edge_tls_termination = true`. TLS terminates at
Cloudflare's edge, so Cloudflare can read your password, TOTP code and the
whole terminal stream. The server refuses to start the tunnel without the
acknowledgement key. A TOTP second factor is then mandatory (`bootstrap.sh`
creates `totp.secret` (0600) and prints the otpauth URI).

## Threat model and limits

- A successful login yields a shell as you: treat the URL, token and password
  as full account access. No sudo handling.
- Controls: loopback-only bind, TLS from the tunnel (requests lacking
  `X-Forwarded-Proto: https` are rejected), single-use URL token with TTL,
  per-IP and global failure backoff with temporary lockout, generic auth
  errors, constant minimum response time, `__Host-` HttpOnly/Secure/Strict
  cookies, Origin checks on POST and WebSocket, strict CSP, single session,
  idle and absolute timeouts, bounded bodies and frames.
- The password is only held in memory during the login request and PAM call;
  Python cannot zero it. It is never logged.
- Idle timeout counts client input and resize only, not output or pings; a
  long silent build is closed at `session.idle_timeout_s`.
- Sleep inhibit: macOS `caffeinate -i -s -w <pid>` (`-s` only on AC power),
  Linux `systemd-inhibit ... tail --pid=<pid> -f /dev/null`. Both end when the
  server dies. Lid-close is not inhibited. Disabled via `inhibit.enabled`.
- Disconnecting destroys the session (single-session, no reattach).

### Account lockout (pam_faillock / MDM)

PAM failures from this service count against your real account. On Fedora,
`pam_faillock` defaults to `deny=3`, equal to the default limiter thresholds,
so a remote attacker holding the URL token could lock you out of the console.
`bootstrap.sh` warns when `/etc/security/faillock.conf` `deny` is not above
`rate_limit.global_max_failures`. Mitigation (manual, you run it): create a
dedicated `/etc/pam.d/remote-terminal` without faillock and set
`auth.pam_service = "remote-terminal"`. macOS MDM lockout policies behave
similarly.

## Verification

```bash
./bootstrap.sh --dev
PYTHONPATH=src .venv/bin/python -m pytest
```

Manual PAM check (the real-password path cannot be automated; automated tests
only prove wrong passwords fail and the conversation ABI is correct):

```bash
PYTHONPATH=src .venv/bin/python -m remote_terminal pam-check
```

It prompts without echo, prints success or failure and stores nothing.

Manual end-to-end checklist (Fedora KDE and macOS):

- [ ] `pam-check` succeeds with the right password and fails with a wrong one.
- [ ] Login from a phone over cellular via Tailscale; shell, resize, extra keys.
- [ ] `pmset -g assertions` (macOS) or `systemd-inhibit --list` (Linux) shows
      the inhibit while connected and drops it after disconnect.
- [ ] Kill -9 the server: the inhibit disappears.
- [ ] Verify `tailscale serve` forwards `X-Forwarded-Proto`/`X-Forwarded-For`
      (not testable on the dev host; set `server.require_forwarded_https=false`
      only for local loopback testing).
- [ ] Fedora: wrong-password burst does not trip faillock (see above).
- [ ] Cloudflared path: URL, token, TOTP and password all required.
