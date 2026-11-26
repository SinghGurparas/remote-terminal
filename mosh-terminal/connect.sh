#!/usr/bin/env bash
# connect.sh: Display connection instructions and mobile commands for Mosh + Tailscale
set -euo pipefail

CURRENT_USER="${USER:-$(id -un)}"
TAILSCALE_BIN="$(command -v tailscale || true)"
TS_IP=""
TS_NAME=""

if [ -n "$TAILSCALE_BIN" ]; then
  TS_IP="$("$TAILSCALE_BIN" ip -4 2>/dev/null || true)"
  TS_NAME="$("$TAILSCALE_BIN" status 2>/dev/null | head -1 | awk '{print $2}' || true)"
fi

HOST_TARGET="${TS_IP:-$(hostname)}"
MOSH_CMD="mosh ${CURRENT_USER}@${HOST_TARGET}"

echo "=========================================================="
echo "          MOSH + TAILSCALE MOBILE CONNECTION INFO         "
echo "=========================================================="
echo ""
echo "User:             $CURRENT_USER"
echo "Tailscale IP:     ${TS_IP:-Not connected}"
echo "Tailscale Host:   ${TS_NAME:-$(hostname)}"
echo ""
echo "----------------------------------------------------------"
echo "1. Connect from your mobile terminal app:"
echo "----------------------------------------------------------"
echo "Run this command on your phone:"
echo ""
echo "    $MOSH_CMD"
echo ""
echo "  • Fallback (if server path error occurs):"
echo "    $MOSH_CMD --server=/opt/homebrew/bin/mosh-server"
echo ""
echo "  • Pro-Tip (Auto-connect directly into persistent tmux):"
echo "    $MOSH_CMD -- tmux new -A -s main"
echo ""
echo "----------------------------------------------------------"
echo "2. Recommended Mobile Apps:"
echo "----------------------------------------------------------"
echo "• iOS (iPhone/iPad):"
echo "    - Blink Shell (Best: native Mosh support & mobile keyboard row)"
echo "    - Termius (Supports Mosh)"
echo ""
echo "• Android (Pixel / Samsung):"
echo "    - Termux: run 'pkg install mosh openssh tmux', then connect"
echo "    - JuiceSSH (with Mosh plugin)"
echo ""
echo "----------------------------------------------------------"
echo "3. Verifying You Are on Your Mac:"
echo "----------------------------------------------------------"
echo "Once connected in Mosh, run:"
echo "    hostname"
echo "It should show '${TS_NAME:-$(hostname)}' (not 'localhost')."
echo ""
echo "----------------------------------------------------------"
echo "4. Persistent tmux Workflow (Never Lose Work):"
echo "----------------------------------------------------------"
echo "• Start or resume a session:"
echo "    tmux new -A -s main"
echo ""
echo "• Detach safely (leaves jobs running in background):"
echo "    Option A (Recommended for touchscreens - avoids accidental exit):"
echo "        tmux detach"
echo ""
echo "    Option B (Keyboard shortcut):"
echo "        Press Ctrl-b, RELEASE Ctrl, then press d"
echo "        (CAUTION: On mobile keyboards, holding Ctrl while pressing d"
echo "         sends Ctrl-d / EOF which exits and destroys the session!)"
echo ""
echo "• Reattach anytime (from phone or Mac laptop):"
echo "    tmux a"
echo "    (or: tmux attach -t main)"
echo "=========================================================="

# Optional Taildrop dispatch
if [ "${1:-}" = "--taildrop" ]; then
  RECIPIENT="${2:-}"
  if [ -z "$RECIPIENT" ]; then
    echo "Usage: ./connect.sh --taildrop <phone-tailnet-name>" >&2
    exit 1
  fi
  TMP_FILE="$(mktemp -t mosh-connect.XXXXXX.txt)"
  cat << EOF > "$TMP_FILE"
# Mosh Connect Command:
$MOSH_CMD

# Direct tmux attach:
$MOSH_CMD -- tmux new -A -s main
EOF
  echo "Sending connection command to $RECIPIENT via Taildrop..."
  "$TAILSCALE_BIN" file cp "$TMP_FILE" "${RECIPIENT}:"
  rm -f "$TMP_FILE"
  echo "✔ Sent! Check the Tailscale notification on your phone."
fi
