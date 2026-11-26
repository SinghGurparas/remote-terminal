# remote-terminal — use your computer's terminal from your phone

**What it does:** you run one command on your computer. It starts a small
private website. You open that website on your phone (from anywhere — home
Wi-Fi, mobile data, another city), type your computer's login password, and
get the computer's terminal on your phone screen. While you are connected, the
computer will not go to sleep.

Works on **macOS** and **Fedora Linux (KDE Plasma)**. Phone: Pixel (Android) with Chrome.

```
 Phone (Chrome) ──► Tailscale (private tunnel) ──► your computer ──► terminal
```

## How the pieces fit (30-second version)

| Piece                             | What it is                                                                                                | Why you need it                                                               |
| --------------------------------- | --------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| **Tailscale**                     | A free app that links your phone and computer into a private network, even on different Wi-Fi/mobile data | Lets the phone reach the computer safely without opening ports on your router |
| **Python 3.11+**                  | The language this tool is written in                                                                      | Runs the server                                                               |
| **remote-terminal** (this folder) | The server + web page                                                                                     | Shows the terminal in the phone browser                                       |

Tailscale is used instead of exposing the computer to the whole internet,
because a password prompt on the public internet gets attacked by bots.

---

## PART 1 — One-time setup on the computer

Do **only the section for your computer**.

### 1A. macOS

1. **Open Terminal** (Spotlight: press `Cmd+Space`, type "Terminal", Enter).
2. **Install Homebrew** (the Mac package installer) if `brew --version` fails:
   go to https://brew.sh and paste the one command it shows.
3. **Install Python** (the server needs 3.11 or newer, 3.14 is best):
   ```bash
   brew install python@3.14
   ```
4. **Install Tailscale** (the private tunnel):
   ```bash
   brew install tailscale
   sudo brew services start tailscale
   ```
   `sudo` asks for your Mac password; this one-time step starts the Tailscale background service.
5. **Log in to Tailscale** (opens a browser; create a free account or sign in with Google/Microsoft/Apple):
   ```bash
   tailscale up
   ```

### 1B. Fedora Linux (KDE Plasma)

1. **Open Konsole** (the terminal app).
2. **Install Python** (Fedora already ships a new enough one; this makes sure):
   ```bash
   sudo dnf install -y python3
   ```
3. **Add the Tailscale package source and install it:**
   ```bash
   sudo dnf config-manager addrepo --from-repofile=https://pkgs.tailscale.com/stable/fedora/tailscale.repo
   sudo dnf install -y tailscale
   ```
4. **Start Tailscale and log in** (opens a browser; use the same account you'll use on the phone):
   ```bash
   sudo systemctl enable --now tailscaled
   sudo tailscale up
   ```
5. **Let your user control Tailscale Serve** (so the tool does not need sudo):
   ```bash
   sudo tailscale set --operator=$USER
   ```

### 1C. Both systems: turn on Tailscale HTTPS (one time, in the browser)

The phone needs a secure (`https://`) address.

1. Open https://login.tailscale.com/admin/dns and sign in.
2. Make sure **MagicDNS** is enabled.
3. Under **HTTPS Certificates**, click **Enable HTTPS**.

### 1D. Install this tool (both systems)

In the terminal, go into this folder and run the installer:

```bash
cd /Users/gurparas.sondhi/Developer/Work/Skeps-org/remote-terminal   # adjust the path on Fedora
./bootstrap.sh
```

What this does: creates a private Python environment inside this folder
(`.venv`), downloads the exact, hash-verified libraries it needs, and checks the
bundled terminal web files. It never uses `sudo` and changes nothing outside
this folder. If it prints an error, read the message — it stops instead of
installing anything unverified.

---

## PART 2 — One-time setup on your Pixel phone

1. Open the **Play Store**, search **Tailscale**, tap **Install**.
2. Open the app, tap **Log in**, and sign in with the **same account** you used on the computer.
3. Turn the switch **on** (a key icon appears at the top of the screen when connected).
4. Use **Chrome** for the next part (it is the default browser on the Pixel).

You should now see your computer listed in the Tailscale app.

---

## PART 3 — Every time you want to use it

**On the computer:**

1. Open the terminal, go to this folder, and run:
   ```bash
   ./start.sh
   ```
   What this does: starts the server (only reachable from the computer itself),
   tells Tailscale to share it privately over HTTPS, and prints a web address
   like:
   ```
   https://my-laptop.tailnet-name.ts.net:8443/#t=AbC123...
   ```
   The part after `#t=` is a **one-time key**. It works once, then expires.
2. **Leave this terminal window open.** `./start.sh` keeps running in it while the
   tool is in use. Keep the computer on and awake.

**On the phone:**

3. Make sure the Tailscale switch is **on**.
4. Type or share the printed address into **Chrome** (tip: copy it on the
   computer and send it to yourself in a chat app).
5. The page asks for your **password**. The username is already filled in. Type
   the same password you use to log in to the computer and tap **Sign in**.
6. You are in. The row of buttons above the keyboard gives you **Esc, Tab,
   Ctrl, arrows** and common symbols that phone keyboards lack.

While you stay connected the computer **will not sleep**. Disconnecting (closing
the browser tab) ends the session and lets it sleep again.

**When finished**, press `Ctrl+C` in that terminal window, or open a second terminal and run:

```bash
./start.sh stop      # shut everything down
./start.sh status    # check whether it is running
```

---

## If something goes wrong

| Problem                                                      | What to do                                                                                                                |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------- |
| `bootstrap.sh` says Python is too old/missing                | Redo step 3 (macOS) or step 2 (Fedora) in Part 1                                                                          |
| `./start.sh` says "Missing .venv"                            | Run `./bootstrap.sh` first                                                                                                |
| Phone cannot open the address                                | Is Tailscale on (key icon)? Is the computer awake and `./start.sh` running? Run `./start.sh status`                       |
| Certificate / HTTPS error                                    | Redo Part 1C (Enable HTTPS), then run `./start.sh stop` and `./start.sh` again                                            |
| "tailscale timed out" / "HTTPS certificates are not enabled" | Redo Part 1C (Enable HTTPS) and open the https://login.tailscale.com link shown in the error, then run `./start.sh` again |
| "Invalid or expired link"                                    | The one-time key was used. Run `./start.sh stop`, then `./start.sh`, and use the new address                              |
| Wrong password keeps failing                                 | Wait a minute (too many tries causes a short delay). Check Caps Lock. On Fedora, see "Account lockout" in `REFERENCE.md`  |
| Computer sleeps anyway on a Mac laptop                       | Closing the lid still sleeps it, and on battery the Mac may sleep. Keep it plugged in with the lid open                   |

## Safety — please read

- Anyone who has the one-time address **and** your password gets full control of
  your account on the computer. Do not share the address; do not post it.
- Tailscale keeps the connection private. Only devices logged in to **your**
  Tailscale account can reach the computer.
- If you cannot use Tailscale, there is a weaker public option (Cloudflare);
  it is not recommended. Details are in `REFERENCE.md`.

## More detail

`REFERENCE.md` holds the technical documentation: security design, all
settings (`config/default.toml`), running the tests, and the manual test checklist.
