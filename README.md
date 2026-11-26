# remote-terminal

Access your computer's terminal securely from your phone (iOS / Android) over a private, end-to-end encrypted [Tailscale](https://tailscale.com) network from anywhere (cellular 5G, Wi-Fi, another city).

```
 Phone (iOS / Android) ──► Tailscale (Encrypted Mesh) ──► Mac / Linux Host ──► Shell
```

This repository provides **two distinct options** tailored to your preference:

| Feature | **Option A: [web-terminal](./web-terminal)** | **Option B: [mosh-terminal](./mosh-terminal)** |
|---|---|---|
| **Interface** | Mobile Safari / Chrome web browser | Native terminal app (Blink, Termius, Termux) |
| **Phone installation** | Zero apps needed (just browser + Tailscale) | Terminal app installed on phone |
| **Connection Protocol** | HTTPS + WebSocket (persistent with 6hr session) | UDP + State Synchronization Protocol (Mosh) |
| **Lock screen / Sleep** | Auto-reconnects when phone wakes | Survives sleep indefinitely with zero drop |
| **Network handoffs** | Resumes upon wake | Instant, seamless roaming (Wi-Fi ↔ 5G) |
| **Process persistence** | Kept alive in background PTY ring buffer | Kept alive via host `tmux` session |
| **Typing Latency** | Web rendering | Instant local predictive echo |

---

## PART 1 — One-Time Shared Prerequisites (Both Options)

Both options communicate through **Tailscale** so your computer is never exposed to the public internet. Complete these steps once:

### 1.1 Install and Start Tailscale on your Computer

#### macOS:
```bash
# 1. Install Homebrew (if not already installed)
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

# 2. Install Tailscale
brew install tailscale

# 3. Start the background service
sudo brew services start tailscale

# 4. Authenticate and connect
tailscale up
```

#### Fedora Linux (KDE Plasma):
```bash
# 1. Add repo and install Tailscale
sudo dnf config-manager addrepo --from-repofile=https://pkgs.tailscale.com/stable/fedora/tailscale.repo
sudo dnf install -y tailscale

# 2. Enable and start tailscaled
sudo systemctl enable --now tailscaled

# 3. Authenticate and connect
sudo tailscale up

# 4. Allow your user to control Tailscale without sudo
sudo tailscale set --operator=$USER
```

#### Ubuntu / Debian Linux:
```bash
# 1. Install Tailscale
curl -fsSL https://tailscale.com/install.sh | sh

# 2. Authenticate and connect
sudo tailscale up
```

### 1.2 Enable Tailscale HTTPS Certificates (One-time, in your browser)
1. Open [https://login.tailscale.com/admin/dns](https://login.tailscale.com/admin/dns) and sign in.
2. Ensure **MagicDNS** is enabled.
3. Scroll to **HTTPS Certificates** and click **Enable HTTPS**.

### 1.3 Install Tailscale on your Mobile Phone
1. **iOS (iPhone/iPad):** Open the **App Store**, search for **Tailscale**, tap **Get**.
2. **Android (Pixel/Samsung):** Open **Google Play Store**, search for **Tailscale**, tap **Install**.
3. Open the Tailscale app on your phone and sign in with the **exact same account** used on your computer.
4. Toggle the switch to **ON** (a VPN / key badge will appear in your phone's status bar).

---

## PART 2 — Option A: Web Terminal (`web-terminal`)

Access your terminal directly inside your phone's web browser without installing any mobile terminal app. Features a **6-hour persistent session** with **automatic reconnect** when waking your phone.

### 2.1 Sequential Installation Commands (Computer)

```bash
# Step 1: Install Python 3.14 (macOS)
brew install python@3.14

# (For Linux: sudo dnf install -y python3 OR sudo apt install -y python3 python3-venv)

# Step 2: Navigate to web-terminal directory
cd remote-terminal/web-terminal

# Step 3: Run the self-contained bootstrapper (creates .venv and verifies SHA256 checksums)
./bootstrap.sh

# Step 4: Start the server
./start.sh
```

### 2.2 Connecting from your Phone

1. When `./start.sh` starts, it outputs a private one-time URL like:
   ```
   https://gps-mac.tail59a560.ts.net:8443/#t=AbC123...
   ```
2. Make sure Tailscale is **ON** on your phone.
3. Open the link in **Chrome** or **Safari** on your phone (you can send the link to yourself via chat/notes).
4. The page will load with your username pre-filled. Enter your computer's login password and tap **Sign in**.
5. You are in. A row of mobile buttons (`Esc`, `Tab`, `Ctrl`, `Alt`, arrows) is provided above your keyboard.

### 2.3 How it behaves on mobile:
- **Lock screen / switching apps:** If your phone sleeps or you switch apps, the background shell **does not die**.
- **Waking up:** When you unlock your phone or switch back to the browser tab, the web client **automatically reconnects** to your running shell, and any output produced while you were away is replayed from the 64KB memory ring buffer.
- **Session Duration:** Active for **6 hours** of idle time (up to 24 hours absolute).

### 2.4 Server Management Commands

```bash
cd remote-terminal/web-terminal

# Check server health and status:
./start.sh status

# Stop and shut down the server:
./start.sh stop
```

---

## PART 3 — Option B: Mosh + tmux + Tailscale (`mosh-terminal`)

The **gold standard for mobile developers**. Immune to cell drops, packet loss, and phone sleep, with instant local typing echo and un-killable background tasks.

### 3.1 Sequential Installation Commands (Computer)

```bash
# Step 1: Navigate to mosh-terminal directory
cd remote-terminal/mosh-terminal

# Step 2: Make setup and connect scripts executable
chmod +x setup.sh connect.sh

# Step 3: Run the automated setup script
./setup.sh
```

`setup.sh` automatically:
- Installs `mosh` and `tmux` via Homebrew (`brew install mosh tmux`) on macOS or dnf/apt on Linux.
- Verifies that SSH port 22 is open on macOS.
- Installs a touch-enabled, mobile-optimized `~/.tmux.conf`.

#### Enabling macOS Remote Login (SSH) — macOS only:
Mosh uses standard SSH for the initial 2-second authentication handshake before switching to UDP.
1. Open **System Settings** on your Mac.
2. Go to **General** ➔ **Sharing**.
3. Toggle **Remote Login** to **ON**.
4. Click the **(i)** info icon and confirm your username (`gurparas.sondhi`) is allowed.

### 3.2 Mobile App Setup (Phone)

* **For iPhone / iPad (iOS):**
  1. Install **[Blink Shell](https://blink.sh/)** (App Store — recommended) or **Termius**.
* **For Android (Pixel / Samsung):**
  1. Install **[Termux](https://termux.dev/)** (from F-Droid or GitHub).
  2. Inside Termux, run:
     ```bash
     pkg install -y mosh openssh tmux
     ```
  *(Alternative: JuiceSSH with the Mosh plugin).*

### 3.3 Connecting from your Phone

1. On your computer, run:
   ```bash
   cd remote-terminal/mosh-terminal
   ./connect.sh
   ```
   This displays your exact connection command:
   ```bash
   mosh <username>@<tailscale-ip-or-host>
   ```

2. *(Optional)* Send the connection command directly to your phone via **Tailscale Taildrop**:
   ```bash
   ./connect.sh --taildrop <phone-device-name>
   ```
   A native notification appears on your phone containing the exact command ready to copy.

3. In your mobile terminal app (Blink, Termius, or Termux), run the command:
   ```bash
   mosh gurparas.sondhi@<tailscale-ip>
   ```
4. Enter your Mac password when prompted.

### 3.4 Managing Persistent Sessions with `tmux`

Once connected via Mosh, start or resume a background `tmux` session:

```bash
# Start a new session or attach to existing:
tmux new -A -s main
```

#### Mobile Touch & Keyboard Shortcuts:
| Action | How to do it |
|---|---|
| **Detach safely (Recommended)** | Type `tmux detach` (avoids accidental `Ctrl-d` exit on touch keyboards) |
| **Detach shortcut** | Press `Ctrl-b`, release Ctrl, then press `d` |
| **Re-attach later** | Run `tmux a` (from phone or Mac laptop) |
| **Direct auto-connect** | `mosh <user>@<ip> -- tmux new -A -s main` |
| **Scroll terminal output** | Swipe up/down with your finger (touch/mouse mode enabled) |
| **Switch panes** | Tap on any pane with your finger |
| **Split screen horizontally** | Press `Ctrl-b` then `\|` |
| **Split screen vertically** | Press `Ctrl-b` then `-` |

---

## PART 4 — Troubleshooting & FAQ

### Phone cannot reach the computer
1. Is Tailscale connected on both your phone and computer? Look for the VPN / key badge on your phone.
2. Test connection by running `tailscale ping <computer-name>` from your phone if using Termux, or check the green dot in the Tailscale app.
3. Make sure the computer is awake. (Mac laptops sleep when the lid is closed on battery unless plugged in or caffeinated).

### Web Terminal: "Invalid or expired link"
The link fragment (`#t=...`) is single-use for initial setup. Once your browser has exchanged it, opening the page again uses the active session cookie. If your session expired (after 24 hours), run `./start.sh stop` and `./start.sh` to generate a fresh link.

### Mosh: "Could not connect to server" or "Permission denied (publickey,password)"
1. Check that **Remote Login** is ON in macOS System Settings ➔ General ➔ Sharing.
2. Check that your Mac password is typed correctly.
3. If using firewall software (e.g. Little Snitch, LuLu), ensure incoming UDP traffic on ports 60000–61000 is allowed from the Tailscale interface (`utun*`).
