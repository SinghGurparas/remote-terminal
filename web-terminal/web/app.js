"use strict";

const API_TOKEN_PATH = "/v1/auth/token";
const API_LOGIN_PATH = "/v1/auth/login";
const API_SESSION_PATH = "/v1/auth/session";
const WS_PATH = "/v1/ws";
const WS_SUBPROTOCOL = "rt.v1";
const TOKEN_FRAGMENT_KEY = "t";
const CTRL_MASK = 0x1f;
const ESC = "\x1b";
const FONT_SIZE_PX = 14;
const WS_NORMAL_CLOSE = 1000;
const RECONNECT_DELAY_MS = 2000;
const EXTRA_KEYS = [
  { label: "Esc", send: ESC },
  { label: "Tab", send: "\t" },
  { label: "Ctrl", modifier: "ctrl" },
  { label: "Alt", modifier: "alt" },
  { label: "↑", send: `${ESC}[A` },
  { label: "↓", send: `${ESC}[B` },
  { label: "←", send: `${ESC}[D` },
  { label: "→", send: `${ESC}[C` },
  { label: "|", send: "|" },
  { label: "~", send: "~" },
  { label: "/", send: "/" },
  { label: "-", send: "-" },
  { label: "PgUp", send: `${ESC}[5~` },
  { label: "PgDn", send: `${ESC}[6~` },
];

const $ = (id) => document.getElementById(id);
const encoder = new TextEncoder();
const modifiers = { ctrl: false, alt: false };
let socket = null;
let terminal = null;
let fitAddon = null;

function setStatus(text) {
  $("status").textContent = text;
}

function takeTokenFromFragment() {
  const params = new URLSearchParams(window.location.hash.slice(1));
  const token = params.get(TOKEN_FRAGMENT_KEY);
  // Drop the token from history/address bar immediately; it is single-use.
  history.replaceState(null, "", window.location.pathname);
  return token;
}

async function postJson(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    credentials: "same-origin",
  });
  const payload = response.status === 204 ? {} : await response.json();
  if (!response.ok) {
    const error = new Error(payload.message || "request failed");
    error.code = payload.error;
    error.retryAfter = payload.retry_after_s;
    throw error;
  }
  return payload;
}

function describeError(error) {
  if (error.code === "rate_limited") {
    return `Too many attempts. Retry in ${Math.ceil(error.retryAfter || 0)}s.`;
  }
  if (error.code === "invalid_credentials") return "Invalid credentials.";
  if (error.code === "session_active") return "A session is already active.";
  return error.message;
}

function applyModifiers(data) {
  let output = data;
  if (modifiers.ctrl && output.length === 1) {
    output = String.fromCharCode(
      output.toUpperCase().charCodeAt(0) & CTRL_MASK,
    );
  }
  if (modifiers.alt) output = ESC + output;
  modifiers.ctrl = modifiers.alt = false;
  document
    .querySelectorAll("#extra-keys button.active")
    .forEach((b) => b.classList.remove("active"));
  return output;
}

function sendInput(data) {
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(encoder.encode(data));
  }
}

function buildExtraKeys() {
  const container = $("extra-keys");
  for (const key of EXTRA_KEYS) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = key.label;
    // pointerdown + preventDefault keeps focus (and the soft keyboard) on the terminal.
    button.addEventListener("pointerdown", (event) => {
      event.preventDefault();
      if (key.modifier) {
        modifiers[key.modifier] = !modifiers[key.modifier];
        button.classList.toggle("active", modifiers[key.modifier]);
      } else {
        sendInput(applyModifiers(key.send));
      }
      terminal.focus();
    });
    container.appendChild(button);
  }
}

function sendResize() {
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(
      JSON.stringify({
        type: "resize",
        cols: terminal.cols,
        rows: terminal.rows,
      }),
    );
  }
}

function fitTerminal() {
  fitAddon.fit();
  sendResize();
}

let reconnectTimer = null;
let sessionExited = false;

function clearReconnect() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
}

function scheduleReconnect() {
  if (reconnectTimer || sessionExited) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connectWebSocket();
  }, RECONNECT_DELAY_MS);
}

function teardownTerminal() {
  clearReconnect();
  if (socket) {
    socket.close();
    socket = null;
  }
  if (terminal) {
    terminal.dispose();
    terminal = null;
  }
  $("extra-keys").replaceChildren();
  $("reconnect-banner").hidden = true;
}

function showLogin(message) {
  teardownTerminal();
  $("terminal-view").hidden = true;
  $("login-view").hidden = false;
  $("password").value = "";
  $("totp").value = "";
  setStatus(message || "");
}

function connectWebSocket() {
  if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
    return;
  }
  const scheme = window.location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(
    `${scheme}://${window.location.host}${WS_PATH}`,
    WS_SUBPROTOCOL,
  );
  socket.binaryType = "arraybuffer";
  socket.addEventListener("open", () => {
    clearReconnect();
    $("reconnect-banner").hidden = true;
    fitTerminal();
  });
  socket.addEventListener("message", (event) => {
    if (event.data instanceof ArrayBuffer) {
      terminal.write(new Uint8Array(event.data));
      return;
    }
    const message = JSON.parse(event.data);
    if (message.type === "exit") {
      sessionExited = true;
      terminal.write("\r\n[process exited]\r\n");
    }
  });
  socket.addEventListener("close", (event) => {
    if (sessionExited) {
      showLogin("Session ended.");
      return;
    }
    if (event.code === 1008) {
      showLogin("Session expired.");
      return;
    }
    $("reconnect-banner").hidden = false;
    scheduleReconnect();
  });
}

function openTerminal() {
  sessionExited = false;
  $("login-view").hidden = true;
  $("terminal-view").hidden = false;
  $("reconnect-banner").hidden = true;
  terminal = new Terminal({ fontSize: FONT_SIZE_PX, cursorBlink: true });
  fitAddon = new FitAddon.FitAddon();
  terminal.loadAddon(fitAddon);
  terminal.open($("terminal"));
  buildExtraKeys();
  connectWebSocket();
  terminal.onData((data) => sendInput(applyModifiers(data)));
  window.addEventListener("resize", fitTerminal);
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", fitTerminal);
  }
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && !sessionExited) {
      if (!socket || socket.readyState === WebSocket.CLOSED) {
        clearReconnect();
        connectWebSocket();
      }
    }
  });
  terminal.focus();
}

async function exchangeToken(token) {
  const info = await postJson(API_TOKEN_PATH, { token });
  $("username").value = info.username;
  $("totp-row").hidden = !info.totp_required;
  $("login-view").hidden = false;
}

async function submitLogin(event) {
  event.preventDefault();
  setStatus("");
  const body = { password: $("password").value };
  if (!$("totp-row").hidden) body.totp = $("totp").value;
  try {
    await postJson(API_LOGIN_PATH, body);
    $("password").value = "";
    openTerminal();
  } catch (error) {
    setStatus(describeError(error));
  }
}

async function checkActiveSession() {
  try {
    const res = await fetch(API_SESSION_PATH, { credentials: "same-origin" });
    if (res.ok) {
      const data = await res.json();
      return !!data.username;
    }
  } catch {
    // network or parse error
  }
  return false;
}

async function main() {
  $("login-form").addEventListener("submit", submitLogin);
  const token = takeTokenFromFragment();
  const hasActiveSession = await checkActiveSession();
  if (hasActiveSession) {
    openTerminal();
    return;
  }
  if (!token) {
    $("login-view").hidden = false;
    setStatus("Open the one-time URL printed by the server.");
    return;
  }
  try {
    await exchangeToken(token);
  } catch (error) {
    $("login-view").hidden = false;
    setStatus(describeError(error));
  }
}

main();
