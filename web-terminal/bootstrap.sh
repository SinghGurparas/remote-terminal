#!/usr/bin/env bash
# Idempotent setup. Never uses sudo. Installs only from hash-pinned lock files
# and verifies vendored web assets; any mismatch aborts (fail closed).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$ROOT/.venv"
CONFIG="${RT_CONFIG:-$ROOT/config/default.toml}"
PYTHON_CANDIDATES=(python3.14 python3.13 python3.12 python3.11 python3)
MIN_PYTHON_CHECK='import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'
FAILLOCK_CONF="/etc/security/faillock.conf"
FAILLOCK_DEFAULT_DENY=3
OPTIONAL_TOOLS=(tailscale cloudflared caffeinate systemd-inhibit)
export PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INPUT=1

WITH_DEV=0
[ "${1:-}" = "--dev" ] && WITH_DEV=1

pick_python() {
  local candidate
  for candidate in "${PYTHON_CANDIDATES[@]}"; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c "$MIN_PYTHON_CHECK" 2>/dev/null; then
      command -v "$candidate"
      return 0
    fi
  done
  return 1
}

sha256_check() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum -c "$1"
  else
    shasum -a 256 -c "$1"
  fi
}

PYTHON_BIN="$(pick_python)" || {
  echo "Python >= 3.11 not found. Install python@3.14 (brew install python@3.14) and retry." >&2
  exit 1
}
echo "Using $PYTHON_BIN ($("$PYTHON_BIN" -c 'import sys; print(sys.version.split()[0])'))"

if [ ! -x "$VENV/bin/python" ]; then
  "$PYTHON_BIN" -m venv "$VENV"
fi

LOCK="$ROOT/requirements.lock"
[ "$WITH_DEV" = 1 ] && LOCK="$ROOT/requirements-dev.lock"
# --only-binary: no sdist builds, whose build requirements would be unpinned.
# If a wheel is missing for this interpreter, pip fails and so do we.
"$VENV/bin/python" -m pip install --quiet --require-hashes --only-binary=:all: -r "$LOCK" || {
  echo "Hash-pinned install failed (likely no wheels for this Python). Use python3.14/3.13." >&2
  exit 1
}

(cd "$ROOT/web/vendor" && sha256_check SHA256SUMS) || {
  echo "Vendored web asset checksum mismatch; refusing to continue." >&2
  exit 1
}

IFS=$'\t' read -r STATE_DIR _PORT _GRACE PROVIDER GLOBAL_MAX < <(
  PYTHONPATH="$ROOT/src" "$VENV/bin/python" -m remote_terminal info --config "$CONFIG"
)

for tool in "${OPTIONAL_TOOLS[@]}"; do
  if command -v "$tool" >/dev/null 2>&1; then echo "found:   $tool"; else echo "missing: $tool"; fi
done

if [ "$PROVIDER" = "cloudflared" ] && [ ! -f "$STATE_DIR/totp.secret" ]; then
  echo "Generating TOTP secret; add this URI to your authenticator app:"
  PYTHONPATH="$ROOT/src" "$VENV/bin/python" -m remote_terminal totp-init --config "$CONFIG"
fi

if [ -r "$FAILLOCK_CONF" ]; then
  DENY="$(sed -n 's/^[[:space:]]*deny[[:space:]]*=[[:space:]]*\([0-9][0-9]*\).*/\1/p' "$FAILLOCK_CONF" | tail -n1)"
  DENY="${DENY:-$FAILLOCK_DEFAULT_DENY}"
  if [ "$DENY" -le "$GLOBAL_MAX" ]; then
    echo "WARNING: pam_faillock deny=$DENY <= rate_limit.global_max_failures=$GLOBAL_MAX." >&2
    echo "Remote failures can lock your local account. See README (dedicated PAM service)." >&2
  fi
fi

echo "Bootstrap complete. Start with ./start.sh"
