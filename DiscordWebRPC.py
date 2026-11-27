
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import webview
from pypresence import Presence

APP_NAME = "roblox web rpc"
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

DEFAULTS = {
    "client_id": "",
    "port": 6473,
    "min_gap": 5,
    "large_image": "roblox",
    "large_text": "roblox",
    "show_timer": True,
    "autostart": False,
    "pages": {
        "game": {"enabled": True, "details": "viewing a game", "state": "{name}"},
        "profile": {"enabled": True, "details": "viewing a profile", "state": "{name}"},
        "community": {"enabled": True, "details": "viewing a community", "state": "{name}"},
        "catalog": {"enabled": True, "details": "browsing the catalog", "state": "{name}"},
        "avatar": {"enabled": True, "details": "editing their avatar", "state": ""},
        "home": {"enabled": True, "details": "on the home page", "state": ""},
        "discover": {"enabled": True, "details": "discovering games", "state": ""},
        "other": {"enabled": True, "details": "browsing roblox", "state": "{name}"},
    },
}


def load_config():
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            saved = json.load(f)
        for k, v in saved.items():
            if k == "pages" and isinstance(v, dict):
                for pk, pv in v.items():
                    if pk in cfg["pages"] and isinstance(pv, dict):
                        cfg["pages"][pk].update(pv)
            elif k in cfg:
                cfg[k] = v
    except (FileNotFoundError, ValueError):
        pass
    return cfg


def save_config(cfg):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def classify(title, url):
    name = re.sub(r"\s*-\s*Roblox\s*$", "", title or "").strip() or "Roblox"
    path = re.sub(r"^https?://[^/]+", "", url or "").split("?")[0]
    if path.startswith("/games/"):
        return "game", name
    if path.startswith("/users/"):
        return "profile", name
    if path.startswith(("/communities/", "/groups/")):
        return "community", name
    if path.startswith(("/catalog/", "/bundles/")):
        return "catalog", name
    if path.startswith("/avatar"):
        return "avatar", name
    if path.startswith("/home"):
        return "home", name
    if path.startswith(("/discover", "/charts")):
        return "discover", name
    return "other", name


class Engine:
    def __init__(self):
        self.cfg = load_config()
        self.lock = threading.Lock()
        self.latest = None
        self.dirty = False
        self.force = False
        self.running = False
        self.connected = False
        self.error = ""
        self.details = ""
        self.state = ""
        self.title = ""
        self.started = None
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self.running:
            return
        if not str(self.cfg["client_id"]).strip().isdigit():
            self.error = "enter your discord application id first numbers only"
            return
        self.error = ""
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        if not self.running:
            return
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self):
        engine = self
        server = rpc = None
        try:
            class Handler(BaseHTTPRequestHandler):
                def _cors(self):
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Access-Control-Allow-Headers", "Content-Type")

                def do_OPTIONS(self):
                    self.send_response(204)
                    self._cors()
                    self.end_headers()

                def do_POST(self):
                    length = int(self.headers.get("Content-Length", 0))
                    try:
                        payload = json.loads(self.rfile.read(length))
                    except Exception:
                        payload = {}
                    with engine.lock:
                        engine.latest = payload
                        engine.dirty = True
                    self.send_response(200)
                    self._cors()
                    self.end_headers()

                def log_message(self, *args):
                    pass

            server = ThreadingHTTPServer(("127.0.0.1", int(self.cfg["port"])), Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()

            rpc = Presence(str(self.cfg["client_id"]).strip())
            rpc.connect()
            self.connected = True

            last_sent = None
            last_time = 0.0
            while not self._stop.is_set():
                time.sleep(0.5)
                with self.lock:
                    if not self.dirty and not self.force:
                        continue
                    data = self.latest or {}
                    forced = self.force
                if time.time() - last_time < float(self.cfg["min_gap"]) and not forced:
                    continue

                result = self._render(data)
                if result is None:
                    if last_sent is not None:
                        rpc.clear()
                        last_sent, self.started = None, None
                    self.details = self.state = self.title = ""
                elif result != last_sent or forced:
                    details, sub = result
                    if self.started is None:
                        self.started = int(time.time())
                    kwargs = {
                        "details": details,
                        "large_image": self.cfg["large_image"] or "roblox",
                        "large_text": self.cfg["large_text"] or "roblox",
                    }
                    if sub:
                        kwargs["state"] = sub
                    if self.cfg["show_timer"]:
                        kwargs["start"] = self.started
                    rpc.update(**kwargs)
                    last_sent = result
                    self.details, self.state = details, sub or ""
                    self.title = data.get("title", "")

                last_time = time.time()
                with self.lock:
                    self.dirty = False
                    self.force = False
        except Exception as e:
            msg = str(e)
            if "10048" in msg or "Address already in use" in msg:
                msg = f"port {self.cfg['port']} is already in use pick another one in settings"
            elif "Could not find Discord" in msg or "pipe" in msg.lower():
                msg = "couldnt reach discord open the desktop app and try again"
            self.error = msg or e.__class__.__name__
        finally:
            try:
                if rpc:
                    rpc.clear()
                    rpc.close()
            except Exception:
                pass
            if server:
                server.shutdown()
                server.server_close()
            self.connected = False
            self.running = False
            self.started = None
            self.details = self.state = self.title = ""

    def _render(self, data):
        if not data or data.get("clear"):
            return None
        key, name = classify(data.get("title", ""), data.get("url", ""))
        page = self.cfg["pages"].get(key, {})
        if not page.get("enabled", True):
            return None

        def fill(template):
            return (template or "").replace("{name}", name).strip()[:128]

        details = fill(page.get("details")) or "browsing roblox"
        if len(details) < 2:
            details += " "
        return details, fill(page.get("state")) or None

    def status(self):
        return {
            "running": self.running,
            "connected": self.connected,
            "error": self.error,
            "details": self.details,
            "state": self.state,
            "title": self.title,
            "started": self.started,
        }


class Api:
    def __init__(self):
        self._engine = Engine()
        self._window = None

    def get_config(self):
        return self._engine.cfg

    def save_config(self, cfg):
        old = self._engine.cfg
        merged = load_config()
        merged.update({k: cfg[k] for k in merged if k != "pages" and k in cfg})
        for pk in merged["pages"]:
            merged["pages"][pk].update(cfg.get("pages", {}).get(pk, {}))
        try:
            merged["port"] = int(merged["port"])
            merged["min_gap"] = max(1, float(merged["min_gap"]))
        except (TypeError, ValueError):
            merged["port"], merged["min_gap"] = old["port"], old["min_gap"]
        save_config(merged)
        self._engine.cfg = merged
        restart = self._engine.running and (
            merged["client_id"] != old["client_id"] or merged["port"] != old["port"]
        )
        if restart:
            self._engine.stop()
            self._engine.start()
        else:
            self._engine.force = True
        return True

    def toggle(self):
        if self._engine.running:
            self._engine.stop()
        else:
            self._engine.start()
        return self.get_status()

    def get_status(self):
        return self._engine.status()

    def minimize(self):
        self._window.minimize()

    def close(self):
        self._engine.stop()
        self._window.destroy()


HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>roblox web rpc</title>
<style>
  :root {
    --bg: #0b1220;
    --bar: #0e1626;
    --panel: #121b2e;
    --raised: #162038;
    --line: #1f2b44;
    --text: #e6ecf7;
    --muted: #8d9ab3;
    --faint: #5d6a85;
    --accent: #8fb4f0;
    --ink: #0b1220;
    --bad: #ff8a95;
  }
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; }
  body {
    background: var(--bg);
    color: var(--text);
    font: 14px/1.5 "Segoe UI Variable Text", "Segoe UI", system-ui, sans-serif;
    -webkit-font-smoothing: antialiased;
    overflow: hidden;
  }
  button, input { font: inherit; color: inherit; }
  :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }

  .shell { display: flex; flex-direction: column; height: 100%; border: 1px solid var(--line); }

  .titlebar { display: flex; flex: none; height: 38px; background: var(--bar); border-bottom: 1px solid var(--line); }
  .drag {
    flex: 1; display: flex; align-items: center; padding: 0 16px;
    font-size: 12.5px; color: var(--muted); user-select: none; -webkit-user-select: none;
  }
  .winctl { display: flex; }
  .winctl button {
    width: 46px; border: 0; background: none; color: var(--muted); cursor: default;
    display: grid; place-items: center; transition: background .15s, color .15s;
  }
  .winctl button:hover { background: rgba(255, 255, 255, .06); color: var(--text); }
  .winctl button.close:hover { background: #c42b3a; color: #fff; }
  .winctl svg { width: 10px; height: 10px; fill: none; stroke: currentColor; stroke-width: 1; stroke-linecap: round; }

  .app { display: grid; grid-template-columns: 200px 1fr; flex: 1; min-height: 0; }

  aside {
    display: flex; flex-direction: column; gap: 2px; padding: 14px 10px;
    background: var(--bar); border-right: 1px solid var(--line);
  }
  .nav {
    background: none; border: 0; border-radius: 8px; padding: 9px 12px; text-align: left;
    color: var(--muted); cursor: pointer; transition: background .15s, color .15s;
  }
  .nav:hover { color: var(--text); background: rgba(255, 255, 255, .04); }
  .nav.active { color: var(--text); background: rgba(255, 255, 255, .07); }
  .side-foot { margin-top: auto; padding: 8px 12px; color: var(--faint); font-size: 12px; }

  main { overflow-y: auto; padding: 28px 32px 100px; scrollbar-width: thin; scrollbar-color: var(--line) transparent; }
  .tab { display: none; max-width: 620px; }
  .tab.active { display: block; animation: enter .2s ease; }
  @keyframes enter { from { opacity: 0; } to { opacity: 1; } }

  h1 { margin: 0 0 4px; font-size: 22px; font-weight: 600; }
  .sub { margin: 0 0 22px; color: var(--muted); }

  .panel { margin-bottom: 14px; padding: 18px; background: var(--panel); border: 1px solid var(--line); border-radius: 10px; }
  .panel h2 { margin: 0 0 14px; font-size: 14px; font-weight: 600; }

  .live { display: flex; justify-content: space-between; align-items: center; gap: 20px; }
  .status { margin-bottom: 4px; color: var(--muted); font-size: 13px; }
  .status.err { color: var(--bad); }
  .l1 { font-weight: 600; }
  .l2 { color: var(--muted); font-size: 13px; }
  .idle { color: var(--faint); }
  .text { min-width: 0; }
  .text div { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

  .btn {
    flex: none; padding: 8px 18px; border: 1px solid transparent; border-radius: 8px;
    background: var(--accent); color: var(--ink); font-weight: 600; cursor: pointer;
    transition: background .15s, border-color .15s;
  }
  .btn:hover { background: #a6c4f5; }
  .btn.ghost { background: transparent; color: var(--text); border-color: #2a3956; }
  .btn.ghost:hover { background: rgba(255, 255, 255, .05); border-color: #3a4b70; }

  .error { display: none; margin-bottom: 14px; padding: 12px 14px; border: 1px solid #4a2530; border-radius: 10px; background: #1d1219; color: #ffc0c7; }
  .error.show { display: block; }

  .field { display: block; margin-bottom: 14px; }
  .field:last-child { margin-bottom: 0; }
  .field span { display: block; margin-bottom: 6px; color: var(--muted); font-size: 13px; }
  input[type=text], input[type=number] {
    width: 100%; padding: 8px 12px; background: var(--bg); border: 1px solid #243350; border-radius: 8px;
    transition: border-color .15s;
  }
  input::placeholder { color: var(--faint); }
  input[type=text]:focus, input[type=number]:focus { outline: none; border-color: var(--accent); }
  .hint { margin-top: 6px; color: var(--faint); font-size: 12px; }
  .cols { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }

  .row { display: flex; justify-content: space-between; align-items: center; gap: 16px; }
  .row + .row { margin-top: 14px; }
  .row small { display: block; color: var(--muted); font-size: 12px; }

  .sw { position: relative; flex: none; width: 38px; height: 22px; }
  .sw input { position: absolute; inset: 0; z-index: 1; margin: 0; opacity: 0; cursor: pointer; }
  .sw i { position: absolute; inset: 0; border-radius: 99px; background: #243350; transition: background .2s; }
  .sw i::after {
    content: ""; position: absolute; top: 3px; left: 3px; width: 16px; height: 16px; border-radius: 50%;
    background: #cdd6e8; transition: transform .2s;
  }
  .sw input:checked + i { background: var(--accent); }
  .sw input:checked + i::after { transform: translateX(16px); background: #fff; }
  .sw input:focus-visible + i { outline: 2px solid var(--accent); outline-offset: 2px; }

  .page-head { display: flex; justify-content: space-between; align-items: center; }
  .page-head b { font-weight: 600; }
  .page-head small { margin-left: 8px; color: var(--faint); font-size: 12px; }
  .page .cols { margin-top: 14px; }
  .page.off .cols { display: none; }
  .page.off .page-head b { color: var(--muted); }
  .token { padding: 1px 6px; border: 1px solid #243350; border-radius: 6px; background: var(--bg); font-size: 12px; color: var(--text); }

  .savebar {
    position: fixed; left: 232px; right: 32px; bottom: 18px; max-width: 620px;
    display: flex; align-items: center; gap: 8px; padding: 10px 12px 10px 16px;
    background: var(--raised); border: 1px solid #2a3956; border-radius: 10px;
    opacity: 0; transform: translateY(8px); pointer-events: none;
    transition: opacity .2s, transform .2s;
  }
  .savebar.show { opacity: 1; transform: none; pointer-events: auto; }
  .savebar span { flex: 1; color: var(--muted); }

  .toast {
    position: fixed; top: 50px; right: 20px; padding: 8px 12px;
    background: var(--raised); border: 1px solid #2a3956; border-radius: 8px;
    opacity: 0; transition: opacity .2s; pointer-events: none;
  }
  .toast.show { opacity: 1; }

  @media (prefers-reduced-motion: reduce) { * { animation: none !important; transition: none !important; } }
</style>
</head>
<body>
<div class="shell">
  <header class="titlebar">
    <div class="drag pywebview-drag-region">roblox web rpc</div>
    <div class="winctl">
      <button id="wMin" aria-label="minimize" title="minimize"><svg viewBox="0 0 10 10"><path d="M1 5h8"/></svg></button>
      <button id="wClose" class="close" aria-label="close" title="close"><svg viewBox="0 0 10 10"><path d="M1.2 1.2l7.6 7.6M8.8 1.2L1.2 8.8"/></svg></button>
    </div>
  </header>

  <div class="app">
    <aside>
      <button class="nav active" data-tab="dashboard">dashboard</button>
      <button class="nav" data-tab="pages">pages</button>
      <button class="nav" data-tab="settings">settings</button>
      <div class="side-foot">the browser extension sends your active roblox tab to this app</div>
    </aside>

    <main>
      <section class="tab active" id="tab-dashboard">
        <h1>dashboard</h1>
        <p class="sub">start sharing and see what discord shows right now</p>

        <div class="panel live">
          <div class="text">
            <div class="status" id="statusText">stopped</div>
            <div class="l1">roblox</div>
            <div class="l2" id="pvDetails"></div>
            <div class="l2" id="pvState"></div>
            <div class="l2" id="pvTime"></div>
          </div>
          <button class="btn" id="toggle">start</button>
        </div>

        <div class="error" id="error"></div>

        <div class="panel">
          <h2>discord application</h2>
          <label class="field">
            <span>application id</span>
            <input type="text" data-k="client_id" placeholder="123456789012345678" autocomplete="off" spellcheck="false">
            <div class="hint">create an application at discord.com/developers/applications and copy its application id</div>
          </label>
        </div>
      </section>

      <section class="tab" id="tab-pages">
        <h1>pages</h1>
        <p class="sub">set what each type of roblox page shows use <span class="token">{name}</span> for the page title</p>
        <div id="pageList"></div>
      </section>

      <section class="tab" id="tab-settings">
        <h1>settings</h1>
        <p class="sub">connection appearance and startup</p>

        <div class="panel">
          <h2>connection</h2>
          <div class="cols">
            <label class="field"><span>listener port</span>
              <input type="number" data-k="port" min="1024" max="65535"></label>
            <label class="field"><span>seconds between updates</span>
              <input type="number" data-k="min_gap" min="1" max="60"></label>
          </div>
          <div class="hint">if you change the port update it in the extensions background.js as well</div>
        </div>

        <div class="panel">
          <h2>appearance</h2>
          <div class="cols">
            <label class="field"><span>large image key</span>
              <input type="text" data-k="large_image" spellcheck="false"></label>
            <label class="field"><span>large image tooltip</span>
              <input type="text" data-k="large_text"></label>
          </div>
          <div class="row">
            <div>show elapsed time<small>adds a timer that counts from when you opened roblox</small></div>
            <label class="sw"><input type="checkbox" data-k="show_timer"><i></i></label>
          </div>
        </div>

        <div class="panel">
          <h2>startup</h2>
          <div class="row">
            <div>start sharing on launch<small>begin as soon as this app opens</small></div>
            <label class="sw"><input type="checkbox" data-k="autostart"><i></i></label>
          </div>
        </div>
      </section>
    </main>
  </div>
</div>

<div class="savebar" id="savebar">
  <span>you have unsaved changes</span>
  <button class="btn ghost" id="discard">discard</button>
  <button class="btn" id="save">save</button>
</div>
<div class="toast" id="toast"></div>

<script>
const LABELS = {
  game:      ["game page", "/games/"],
  profile:   ["profile", "/users/"],
  community: ["community", "/communities/"],
  catalog:   ["catalog", "/catalog/"],
  avatar:    ["avatar editor", "/avatar"],
  home:      ["home", "/home"],
  discover:  ["discover", "/discover"],
  other:     ["everything else", "any other roblox page"]
};

const $ = s => document.querySelector(s);
let cfg = null, saved = null, dirty = false, status = {};

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
function setDirty(v) { dirty = v; $("#savebar").classList.toggle("show", v); }
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 1600);
}

function build() {
  document.querySelectorAll("[data-k]").forEach(el => {
    if (el.type === "checkbox") el.checked = !!cfg[el.dataset.k];
    else el.value = cfg[el.dataset.k] ?? "";
  });
  $("#pageList").innerHTML = Object.keys(LABELS).map(key => {
    const p = cfg.pages[key], [name, path] = LABELS[key];
    return `<div class="panel page ${p.enabled ? "" : "off"}">
      <div class="page-head">
        <div><b>${name}</b><small>${path}</small></div>
        <label class="sw"><input type="checkbox" data-p="${key}" data-f="enabled" ${p.enabled ? "checked" : ""} aria-label="show ${name}"><i></i></label>
      </div>
      <div class="cols">
        <label class="field"><span>first line</span><input type="text" data-p="${key}" data-f="details" value="${esc(p.details)}"></label>
        <label class="field"><span>second line</span><input type="text" data-p="${key}" data-f="state" value="${esc(p.state)}"></label>
      </div>
    </div>`;
  }).join("");
}

document.addEventListener("input", e => {
  const el = e.target;
  if (!cfg || !(el.dataset.k || el.dataset.p)) return;
  const val = el.type === "checkbox" ? el.checked : (el.type === "number" ? Number(el.value) : el.value);
  if (el.dataset.p) {
    cfg.pages[el.dataset.p][el.dataset.f] = val;
    if (el.dataset.f === "enabled") el.closest(".page").classList.toggle("off", !val);
  } else cfg[el.dataset.k] = val;
  setDirty(JSON.stringify(cfg) !== JSON.stringify(saved));
});

document.querySelectorAll(".nav").forEach(b => b.addEventListener("click", () => {
  document.querySelectorAll(".nav").forEach(n => n.classList.toggle("active", n === b));
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.id === "tab-" + b.dataset.tab));
}));

$("#wMin").addEventListener("click", () => pywebview.api.minimize());
$("#wClose").addEventListener("click", () => pywebview.api.close());

async function save() {
  await pywebview.api.save_config(cfg);
  saved = JSON.parse(JSON.stringify(cfg));
  setDirty(false);
  toast("saved");
}
$("#save").addEventListener("click", save);
$("#discard").addEventListener("click", () => { cfg = JSON.parse(JSON.stringify(saved)); build(); setDirty(false); });
$("#toggle").addEventListener("click", async () => {
  if (dirty) await save();
  status = await pywebview.api.toggle();
  render();
  setTimeout(poll, 400);
});

function fmt(sec) {
  const h = Math.floor(sec / 3600), m = Math.floor(sec % 3600 / 60), s = sec % 60;
  return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0");
}

function render() {
  const s = status, st = $("#statusText");
  st.classList.toggle("err", !!s.error);
  st.textContent = s.error ? "something went wrong" : s.connected ? "running" : s.running ? "starting" : "stopped";

  const btn = $("#toggle");
  btn.textContent = s.running ? "stop" : "start";
  btn.classList.toggle("ghost", !!s.running);

  const err = $("#error");
  err.textContent = s.error || "";
  err.classList.toggle("show", !!s.error);

  const idle = !s.details, d = $("#pvDetails");
  d.classList.toggle("idle", idle);
  d.textContent = idle ? (s.connected ? "waiting for a roblox tab" : "not sharing") : s.details;
  $("#pvState").textContent = s.state || "";
  $("#pvTime").textContent = (!idle && s.started && cfg && cfg.show_timer)
    ? fmt(Math.max(0, Math.floor(Date.now() / 1000) - s.started)) + " elapsed" : "";
}

async function poll() { try { status = await pywebview.api.get_status(); render(); } catch (e) {} }

window.addEventListener("pywebviewready", async () => {
  cfg = await pywebview.api.get_config();
  saved = JSON.parse(JSON.stringify(cfg));
  build();
  await poll();
  if (cfg.autostart && !status.running && String(cfg.client_id).trim()) {
    status = await pywebview.api.toggle();
    render();
  }
  setInterval(poll, 1000);
});
</script>
</body>
</html>
"""


def main():
    api = Api()
    window = webview.create_window(
        APP_NAME,
        html=HTML,
        js_api=api,
        width=1000,
        height=700,
        resizable=False,
        frameless=True,
        easy_drag=False,
        background_color="#0b1220",
    )
    api._window = window
    window.events.closed += api._engine.stop
    webview.start()


if __name__ == "__main__":
    main()