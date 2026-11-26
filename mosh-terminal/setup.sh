#!/usr/bin/env bash
# setup.sh: Automated installer and validator for Mosh + tmux + Tailscale
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OS="$(uname -s)"

echo "=== Mosh + tmux + Tailscale Setup ==="

# 1. Check & Install mosh and tmux
install_dependencies() {
  local missing=()
  command -v mosh >/dev/null 2>&1 || missing+=(mosh)
  command -v tmux >/dev/null 2>&1 || missing+=(tmux)

  if [ ${#missing[@]} -eq 0 ]; then
    echo "✔ mosh and tmux are already installed."
    return 0
  fi

  echo "Installing missing dependencies: ${missing[*]}..."
  if [ "$OS" = "Darwin" ]; then
    if ! command -v brew >/dev/null 2>&1; then
      echo "Error: Homebrew is required on macOS. Install it from https://brew.sh first." >&2
      exit 1
    fi
    brew install "${missing[@]}"
  elif [ "$OS" = "Linux" ]; then
    if command -v dnf >/dev/null 2>&1; then
      sudo dnf install -y "${missing[@]}"
    elif command -v apt-get >/dev/null 2>&1; then
      sudo apt-get update && sudo apt-get install -y "${missing[@]}"
    else
      echo "Error: Unsupported package manager. Please install ${missing[*]} manually." >&2
      exit 1
    fi
  else
    echo "Error: Unsupported OS '$OS'." >&2
    exit 1
  fi
  echo "✔ Dependencies installed successfully."
}

# 2. Check macOS Remote Login (SSH)
check_remote_login() {
  if [ "$OS" = "Darwin" ]; then
    echo "Checking macOS Remote Login (SSH)..."
    if nc -z -G 1 127.0.0.1 22 2>/dev/null; then
      echo "✔ Remote Login (SSH) is enabled and listening on port 22."
    else
      echo "⚠ Notice: Port 22 is not open."
      echo "  To allow Mosh to establish its initial handshake, enable Remote Login:"
      echo "  Open System Settings ➔ General ➔ Sharing ➔ Turn 'Remote Login' ON."
    fi
  fi
}

# 3. Check Tailscale
check_tailscale() {
  echo "Checking Tailscale status..."
  if ! command -v tailscale >/dev/null 2>&1; then
    echo "⚠ Tailscale CLI not found in PATH."
    echo "  Ensure Tailscale is installed from https://tailscale.com/download"
    return 0
  fi

  local ts_ip
  ts_ip="$(tailscale ip -4 2>/dev/null || true)"
  if [ -n "$ts_ip" ]; then
    echo "✔ Tailscale is running. Device IP: $ts_ip"
  else
    echo "⚠ Tailscale is installed but may not be logged in or running."
    echo "  Run 'tailscale up' to connect your tailnet."
  fi
}

# 4. Configure tmux.conf
configure_tmux() {
  local target="$HOME/.tmux.conf"
  if [ -f "$target" ]; then
    echo "✔ Existing ~/.tmux.conf found. Leaving it intact."
    echo "  (To use the mobile-optimized profile, inspect $ROOT/tmux.conf)"
  else
    cp "$ROOT/tmux.conf" "$target"
    echo "✔ Installed mobile-optimized ~/.tmux.conf"
  fi
}

# 5. Configure PATH for non-interactive SSH (macOS Homebrew)
configure_non_interactive_path() {
  if [ "$OS" = "Darwin" ] && [ -d "/opt/homebrew/bin" ]; then
    local zshenv="$HOME/.zshenv"
    if ! grep -q "/opt/homebrew/bin" "$zshenv" 2>/dev/null; then
      echo "Adding /opt/homebrew/bin to $zshenv for non-interactive SSH..."
      cat << 'EOF' >> "$zshenv"

# Homebrew for non-interactive SSH / Mosh sessions
if [ -d "/opt/homebrew/bin" ]; then
  export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:$PATH"
fi
EOF
      echo "✔ Configured $zshenv"
    else
      echo "✔ Non-interactive PATH in ~/.zshenv already includes Homebrew."
    fi
  fi
}

install_dependencies
check_remote_login
check_tailscale
configure_tmux
configure_non_interactive_path

echo ""
echo "=== Setup Complete! ==="
echo "Run ./connect.sh to view your mobile connection details."
