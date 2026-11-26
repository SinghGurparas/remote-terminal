#!/usr/bin/env bash
# Idempotent launcher: start | stop | status. Arguments are passed as argv, never evaluated.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$ROOT/.venv/bin/python"
CONFIG="${RT_CONFIG:-$ROOT/config/default.toml}"
HEALTH_PATH="/v1/health"
HEALTH_TIMEOUT_S=2
STOP_POLL_INTERVAL_S=0.1
STOP_EXTRA_WAIT_S=2
POLLS_PER_SECOND=10

[ -x "$PYTHON" ] || { echo "Missing .venv: run ./bootstrap.sh first" >&2; exit 1; }
export PYTHONPATH="$ROOT/src"

CONFIG_ARGS=(--config "$CONFIG")
if [ -n "${RT_CONFIG_OVERRIDE:-}" ]; then
  CONFIG_ARGS+=(--config-override "$RT_CONFIG_OVERRIDE")
fi

IFS=$'\t' read -r STATE_DIR PORT GRACE_S _PROVIDER _GLOBAL_MAX < <("$PYTHON" -m remote_terminal info "${CONFIG_ARGS[@]}")
PIDFILE="$STATE_DIR/server.pid"

is_server_pid() {
  local pid="$1"
  kill -0 "$pid" 2>/dev/null && ps -p "$pid" -o command= | grep -q "remote_terminal"
}

current_pid() {
  [ -f "$PIDFILE" ] || return 1
  local pid
  pid="$(cat "$PIDFILE")"
  if is_server_pid "$pid"; then
    echo "$pid"
  else
    rm -f "$PIDFILE"
    return 1
  fi
}

health_ok() {
  curl -fsS --max-time "$HEALTH_TIMEOUT_S" "http://127.0.0.1:$PORT$HEALTH_PATH" >/dev/null 2>&1
}

cmd_status() {
  local pid
  if pid="$(current_pid)"; then
    if health_ok; then echo "running (pid $pid, healthy)"; else echo "running (pid $pid, starting or unhealthy)"; fi
    return 0
  fi
  echo "not running"
  return 1
}

cmd_start() {
  mkdir -p "$STATE_DIR"
  chmod 700 "$STATE_DIR"
  local pid
  if pid="$(current_pid)"; then
    echo "already running (pid $pid)"
    return 0
  fi
  # noclobber makes the create atomic (O_EXCL): a concurrent start loses the race.
  if ! (set -o noclobber; echo "$$" >"$PIDFILE") 2>/dev/null; then
    echo "another start is in progress" >&2
    return 1
  fi
  # exec keeps this PID, so the pidfile written above identifies the server.
  exec "$PYTHON" -m remote_terminal run "${CONFIG_ARGS[@]}"
}

cmd_stop() {
  local pid
  if ! pid="$(current_pid)"; then
    echo "not running"
    return 0
  fi
  kill -TERM "$pid"
  local polls=$(((GRACE_S + STOP_EXTRA_WAIT_S) * POLLS_PER_SECOND))
  local i
  for ((i = 0; i < polls; i++)); do
    kill -0 "$pid" 2>/dev/null || break
    sleep "$STOP_POLL_INTERVAL_S"
  done
  if kill -0 "$pid" 2>/dev/null; then
    kill -KILL "$pid"
  fi
  rm -f "$PIDFILE"
  echo "stopped"
}

case "${1:-start}" in
  start) cmd_start ;;
  stop) cmd_stop ;;
  status) cmd_status ;;
  *) echo "usage: $0 [start|stop|status]" >&2; exit 2 ;;
esac
