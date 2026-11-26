# Mosh + tmux + Tailscale Mobile Terminal

Connect to your computer's terminal from your phone with **zero disconnects**, **instant local typing echo**, and **persistent background sessions**.

---

## Why this setup?

- **Immune to phone sleep:** Standard SSH and WebSockets disconnect when your phone screen locks. Mosh uses UDP and State Synchronization Protocol (SSP); you can lock your phone for hours and wake it back up with zero reconnect delay.
- **Seamless roaming:** Walk from home Wi-Fi onto 5G or through dead zones without dropping your terminal.
- **Zero latency:** Mosh speculatively predicts and displays your keystrokes locally before server acknowledgment.
- **Un-killable background tasks:** `tmux` runs on your computer. Long-running builds, servers, or scripts continue running even if your phone runs out of battery.

---

## 1. Quickstart (On your computer)

```bash
cd mosh-terminal
chmod +x setup.sh connect.sh
./setup.sh
```

`setup.sh` will:
1. Verify / install `mosh` and `tmux` via Homebrew (macOS) or dnf/apt (Linux).
2. Check that macOS Remote Login (SSH) is enabled on port 22.
3. Check Tailscale status and retrieve your Tailscale IP.
4. Install the mobile-optimized `~/.tmux.conf` (touch/mouse enabled, no Esc lag).

---

## 2. Connect from your Phone

Run:
```bash
./connect.sh
```

It prints your exact command:
```bash
mosh <username>@<tailscale-ip-or-host>
```

### Mobile Apps Setup

#### iOS (iPhone / iPad)
1. Install **[Blink Shell](https://blink.sh/)** (App Store) or **Termius**.
2. Open Blink Shell and run:
   ```bash
   mosh <username>@<tailscale-ip>
   ```
3. Type your Mac password when prompted.

#### Android (Pixel, Samsung, etc.)
1. Install **[Termux](https://termux.dev/)** (from F-Droid or GitHub releases).
2. Inside Termux, run:
   ```bash
   pkg install -y mosh openssh tmux
   mosh <username>@<tailscale-ip>
   ```
3. *(Alternative: JuiceSSH with the Mosh plugin).*

---

## 3. Persistent Sessions with tmux

Once inside the Mosh terminal on your phone, start or resume a named tmux session:

```bash
tmux new -A -s main
```

*(Tip: Confirm you are on your Mac by running `hostname` — it should display your Mac's name, not `localhost`)*.

### Detaching Safely (Leaving Commands Running in Background):
- **Recommended for Touchscreens:** Simply type:
  ```bash
  tmux detach
  ```
- **Keyboard Shortcut:** Press `Ctrl-b`, **release Ctrl**, then press `d`.
  > [!WARNING]
  > On mobile keyboards, holding `Ctrl` while pressing `d` sends `Ctrl-d` (`EOF`/`exit`), which terminates your shell and kills the session! Typing `tmux detach` avoids this mistake.

### Reattaching:
- From your phone or your Mac physical keyboard, run:
  ```bash
  tmux a
  ```

### Pro-Tip: Direct Auto-Attach in One Command:
```bash
mosh <username>@<tailscale-ip> -- tmux new -A -s main
```

### Other Mobile Shortcuts:
- **Split horizontal**: `Ctrl-b` then `|`
- **Split vertical**: `Ctrl-b` then `-`
- **Scroll**: Swipe with your finger (touch/mouse mode is enabled).

---

## 4. Send Command to Phone via Taildrop

You can send the connection command directly to your phone using Tailscale Taildrop:

```bash
./connect.sh --taildrop <phone-tailnet-name>
```

A notification will pop up on your phone from the Tailscale app with the command ready to copy.
