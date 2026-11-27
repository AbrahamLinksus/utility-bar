"""TabDeck server.

Serves the tablet page and runs actions on this Windows PC.
The tablet sends small JSON messages like {"action": "volume.set", "value": 40}
to POST /api/action, and polls GET /api/state for live values.

Run:  .venv\\Scripts\\python.exe server.py
"""
import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# Started with pythonw.exe (no console window): send output to a log file instead.
if sys.stdout is None or sys.stderr is None:
    _log = open(ROOT / "tabdeck.log", "a", buffering=1, encoding="utf-8")
    sys.stdout = sys.stderr = _log

import dev_github  # noqa: E402
import eq  # noqa: E402
import browser_tabs  # noqa: E402
import site_icons  # noqa: E402
import app_icons  # noqa: E402

try:  # Windows virtual desktops (count, current, switch, create)
    from pyvda import VirtualDesktop, get_virtual_desktops
except ImportError:
    VirtualDesktop = None


def desktops():
    if VirtualDesktop is None:
        return None
    try:
        return {"count": len(get_virtual_desktops()), "current": VirtualDesktop.current().number}
    except Exception:
        return None


def desktop_action(a):
    if VirtualDesktop is None:
        raise ActionError("Desktop switching needs the pyvda library")
    if a == "desktop.view":
        press("LWIN", "TAB")
        return {"ok": True, "desktops": desktops()}
    if a == "desktop.new":
        VirtualDesktop.create().go()
        return {"ok": True, "message": "New desktop", "desktops": desktops()}
    d = desktops()
    target = d["current"] + (1 if a == "desktop.next" else -1)
    if 1 <= target <= d["count"]:
        VirtualDesktop(target).go()
        return {"ok": True, "desktops": desktops()}
    edge = "last" if a == "desktop.next" else "first"
    return {"ok": True, "message": f"Already on the {edge} desktop", "desktops": d}
from media_sessions import MediaSessions  # noqa: E402

MEDIA = MediaSessions()


SITE_TABS = None  # started in main()


def sites():
    return CFG.get("sites") or browser_tabs.DEFAULT_SITES
CONFIG_PATH = ROOT / "config.json"
STATIC = ROOT / "static"

# Optional libraries. Each feature degrades to a clear error if its library is missing.
try:
    import psutil
except ImportError:
    psutil = None
try:
    import screen_brightness_control as sbc
except ImportError:
    sbc = None
try:
    import comtypes
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
except ImportError:
    AudioUtilities = None

# Each request runs on its own thread; actions and state reads take turns.
LOCK = threading.Lock()
_com_ready = threading.local()


def com_init():
    """Windows audio (COM) must be initialised once on every thread that uses it."""
    if AudioUtilities is not None and not getattr(_com_ready, "done", False):
        comtypes.CoInitialize()
        _com_ready.done = True

user32 = ctypes.windll.user32


# ---------------------------------------------------------------- config

def load_config():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def save_config():
    tmp = CONFIG_PATH.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(CFG, f, indent=2)
    os.replace(tmp, CONFIG_PATH)


CFG = load_config()


class ActionError(Exception):
    pass


# ---------------------------------------------------------------- volume

def _endpoint():
    if AudioUtilities is None:
        raise ActionError("Volume control needs pycaw (pip install pycaw)")
    dev = AudioUtilities.GetSpeakers()
    ep = getattr(dev, "EndpointVolume", None)  # newer pycaw
    if ep is not None:
        return ep
    from ctypes import POINTER, cast
    iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(iface, POINTER(IAudioEndpointVolume))


def get_volume():
    try:
        ep = _endpoint()
        return round(ep.GetMasterVolumeLevelScalar() * 100), bool(ep.GetMute())
    except Exception:
        return None, None


def set_volume(value, muted=None):
    ep = _endpoint()
    ep.SetMasterVolumeLevelScalar(max(0.0, min(1.0, value / 100)), None)
    if muted is not None:
        ep.SetMute(1 if muted else 0, None)


# ---------------------------------------------------------------- brightness

_bright = {"value": None, "read_at": 0.0, "error": None}


def get_brightness():
    # Monitor reads can be slow (DDC/CI), so cache for 15 s.
    if sbc is None:
        return None
    if time.time() - _bright["read_at"] > 15:
        _bright["read_at"] = time.time()
        try:
            _bright["value"] = int(sbc.get_brightness(display=0)[0])
            _bright["error"] = None
        except Exception as e:
            _bright["value"] = None
            _bright["error"] = str(e)
    return _bright["value"]


def set_brightness(value):
    if sbc is None:
        raise ActionError("Brightness control needs screen-brightness-control")
    try:
        sbc.set_brightness(int(value))
    except Exception as e:
        raise ActionError("This monitor doesn't accept brightness changes. "
                          "Turn on DDC/CI in the monitor's own menu.") from e
    _bright["value"] = int(value)
    _bright["read_at"] = time.time()


# ---------------------------------------------------------------- keyboard

VK = {"LWIN": 0x5B, "SHIFT": 0x10, "S": 0x53, "D": 0x44, "PRTSC": 0x2C, "TAB": 0x09,
      "PLAY": 0xB3, "NEXT": 0xB0, "PREV": 0xB1}


def press(*names):
    codes = [VK[n] for n in names]
    for c in codes:
        user32.keybd_event(c, 0, 0, 0)
    time.sleep(0.03)
    for c in reversed(codes):
        user32.keybd_event(c, 0, 2, 0)  # KEYEVENTF_KEYUP


# ---------------------------------------------------------------- apps

def all_apps():
    return CFG["apps"] + (CFG.get("more_apps") or [])


def find_app(app_id):
    for a in all_apps():
        if a["id"] == app_id:
            return a
    raise ActionError("No button with that id")


def launch(app):
    path = os.path.expandvars(os.path.expanduser(app["path"]))
    args = app.get("args") or []
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen([path, *args], creationflags=flags, close_fds=True, cwd=str(Path.home()))
    except FileNotFoundError:
        if args:
            raise ActionError(f"Can't find {path}")
        try:
            os.startfile(path)  # shell paths, URLs, documents
        except OSError as e:
            raise ActionError(f"Can't open {path}") from e


def process_name(app):
    if "process" in app:
        return (app["process"] or "").lower()  # "" turns off running detection
    return os.path.basename(os.path.expandvars(app["path"])).lower()


def running_ids():
    if psutil is None:
        return []
    names = set()
    for p in psutil.process_iter(["name"]):
        n = p.info.get("name")
        if n:
            names.add(n.lower())
    return [a["id"] for a in all_apps() if process_name(a) and process_name(a) in names]


# ---------------------------------------------------------------- dev / github

def app_by_id(app_id):
    return next((a for a in CFG["apps"] if a["id"] == app_id), None)


def open_url(url):
    if not str(url).startswith("https://github.com/"):
        raise ActionError("Only GitHub links can be opened from the Dev tab")
    ff = app_by_id("firefox")
    if ff:
        launch({**ff, "args": [*(ff.get("args") or []), url]})
    else:
        os.startfile(url)


def open_repo(repo, where):
    path = dev_github.local_path(repo)
    if where == "browser":
        open_url(f"https://github.com/{repo}")
        return f"Opening {repo} on GitHub"
    if not path:
        raise ActionError(f"No local copy of {repo} found. Add its folder under dev.repo_paths in config.json.")
    name = repo.split("/")[-1]
    if where == "claude":
        launch({"path": "wt.exe", "args": ["-d", path, "claude"]})
        return f"Starting Claude Code in {name}"
    if where == "orca":
        orca = app_by_id("orca")
        if not orca:
            raise ActionError("Add an Orca button first so TabDeck knows where Orca is")
        launch({**orca, "args": [*(orca.get("args") or []), path]})
        return f"Opening {name} in Orca"
    if where == "files":
        launch({"path": "explorer.exe", "args": [path]})
        return f"Opening {name} folder"
    raise ActionError("Unknown place to open the repo")


# ---------------------------------------------------------------- power

_schedule = {"end": None}

POWER_COMMANDS = {
    "power.sleep": lambda: ctypes.windll.powrprof.SetSuspendState(0, 1, 0),
    "power.hibernate": lambda: subprocess.run(["shutdown", "/h"]),
    "power.restart": lambda: subprocess.run(["shutdown", "/r", "/t", "0"]),
    "power.shutdown": lambda: subprocess.run(["shutdown", "/s", "/t", "0"]),
    "power.sign_out": lambda: subprocess.run(["shutdown", "/l"]),
}

TEST_MODE_MSG = "Test mode: nothing happened. Set power_enabled to true in config.json to make this key work."


DELAYED = {"power.shutdown": "/s", "power.restart": "/r"}
UNDO_SECONDS = 10
_pending = {"action": None, "end": None}


def pending_power():
    if _pending["end"] and _pending["end"] > time.time():
        return {"action": _pending["action"], "end": int(_pending["end"] * 1000),
                "test_mode": not CFG.get("power_enabled")}
    return None


def power_delayed(action):
    """Ask Windows to shut down or restart in 10 seconds; power_cancel() stops it."""
    if pending_power():
        return {"ok": True, "pending": pending_power()}
    if CFG.get("power_enabled"):
        verb = "Restarting" if action == "power.restart" else "Shutting down"
        r = subprocess.run(["shutdown", DELAYED[action], "/t", str(UNDO_SECONDS),
                            "/c", f"{verb} from TabDeck. Tap Undo on the tablet to stop."],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode != 0:
            return {"ok": False, "message": "Windows refused. Another shutdown may already be scheduled."}
    _pending.update(action=action, end=time.time() + UNDO_SECONDS)
    return {"ok": True, "pending": pending_power()}


def power_cancel():
    was = pending_power()
    if CFG.get("power_enabled"):
        subprocess.run(["shutdown", "/a"], capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    _pending.update(action=None, end=None)
    _schedule["end"] = None  # "shutdown /a" also cancels a timer shutdown
    what = "Restart" if was and was["action"] == "power.restart" else "Shut down"
    return {"ok": True, "message": f"{what} cancelled"}


def power(action):
    if not CFG.get("power_enabled"):
        return {"ok": True, "test_mode": True, "message": TEST_MODE_MSG}
    # Reply to the tablet first, then act.
    threading.Timer(0.6, POWER_COMMANDS[action]).start()
    return {"ok": True, "message": "Done"}


# ---------------------------------------------------------------- stats

_net = {"t": time.time(), "recv": None}


def stats():
    if psutil is None:
        return {}
    now = time.time()
    recv = psutil.net_io_counters().bytes_recv
    speed = 0.0
    if _net["recv"] is not None and now > _net["t"]:
        speed = (recv - _net["recv"]) / (now - _net["t"]) / 1_000_000
    _net.update(t=now, recv=recv)
    return {"cpu": psutil.cpu_percent(interval=None),
            "ram": psutil.virtual_memory().percent,
            "net": round(speed, 2)}


def state():
    vol, muted = get_volume()
    end = _schedule["end"]
    if end and end < time.time():
        _schedule["end"] = end = None
    return {"volume": vol, "muted": muted, "brightness": get_brightness(),
            "running": running_ids(), "stats": stats(),
            "schedule_end": int(end * 1000) if end else None,
            "media": MEDIA.snapshot(),
            "sites_open": sorted(SITE_TABS.open),
            "power_pending": pending_power(),
            "desktops": desktops(),
            # Changes whenever the page file changes, so open tablets reload themselves.
            "build": str(int((STATIC / "index.html").stat().st_mtime)),
            "power_enabled": bool(CFG.get("power_enabled"))}


# ---------------------------------------------------------------- actions

def clean_button(msg):
    name = str(msg.get("name", "")).strip()
    path = str(msg.get("path", "")).strip()
    if not name or not path:
        raise ActionError("A button needs a name and a program path")
    args = msg.get("args") or []
    if isinstance(args, str):
        args = args.split()
    return {"name": name, "path": path, "args": [str(a) for a in args],
            "icon": str(msg.get("icon") or "browser")}


def handle(msg):
    a = msg.get("action", "")

    if a == "volume.set":
        set_volume(float(msg["value"]), msg.get("muted"))
        return {"ok": True}
    if a == "volume.mute":
        ep = _endpoint()
        ep.SetMute(1 if msg.get("muted") else 0, None)
        return {"ok": True, "message": "Volume muted" if msg.get("muted") else "Volume unmuted"}
    if a == "brightness.set":
        set_brightness(float(msg["value"]))
        return {"ok": True}

    if a == "app.launch":
        app = find_app(msg.get("id"))
        launch(app)
        return {"ok": True, "message": f"Opening {app['name']}"}

    if a in ("media.play_pause", "media.next", "media.previous", "media.seek"):
        cmd = a.split(".", 1)[1]
        if MEDIA.has_sessions():
            ok = MEDIA.control(msg.get("session"), cmd, msg.get("seconds"))
            if not ok and cmd != "seek":
                return {"ok": False, "message": "That app didn't accept the command"}
            return {"ok": True, "media": MEDIA.snapshot()}
        if cmd == "seek":
            return {"ok": False, "message": "Nothing is playing"}
        press({"play_pause": "PLAY", "next": "NEXT", "previous": "PREV"}[cmd])  # fallback: media keys
        return {"ok": True}

    if a == "screen.screenshot":
        press("LWIN", "PRTSC")
        return {"ok": True, "message": "Screenshot saved to Pictures\\Screenshots"}
    if a == "screen.snip":
        press("LWIN", "SHIFT", "S")
        return {"ok": True, "message": "Snipping tool opened"}
    if a == "window.show_desktop":
        press("LWIN", "D")
        return {"ok": True, "message": "Showing desktop"}

    if a == "power.lock":
        user32.LockWorkStation()
        return {"ok": True, "message": "PC locked"}
    # Shut down / Restart never happen straight away: a 10-second countdown you can undo.
    if a in ("desktop.next", "desktop.prev", "desktop.new", "desktop.view"):
        return desktop_action(a)

    if a in DELAYED:
        return power_delayed(a)
    if a == "power.cancel":
        return power_cancel()

    if a in POWER_COMMANDS:
        return power(a)
    if a == "power.schedule":
        minutes = int(msg.get("in_minutes", 30))
        if not CFG.get("power_enabled"):
            return {"ok": True, "test_mode": True, "message": TEST_MODE_MSG}
        subprocess.run(["shutdown", "/s", "/t", str(minutes * 60)])
        _schedule["end"] = time.time() + minutes * 60
        return {"ok": True, "message": f"Shutting down in {minutes} min"}
    if a == "power.schedule_cancel":
        if CFG.get("power_enabled"):
            subprocess.run(["shutdown", "/a"])
        _schedule["end"] = None
        return {"ok": True, "message": "Scheduled shutdown cancelled"}

    if a in ("site.focus", "site.open"):
        site = next((s for s in sites() if s["id"] == msg.get("id")), None)
        if not site:
            raise ActionError("No site key with that id")
        if a == "site.focus":
            title = browser_tabs.focus(site)
            if not title:
                return {"ok": False, "message": f"No {site['name']} tab is open. Hold the key to open one."}
            SITE_TABS.open.add(site["id"])
            return {"ok": True, "message": f"Switched to {site['name']}"}
        ff = app_by_id("firefox")
        if ff:
            launch({**ff, "args": [*(ff.get("args") or []), site["url"]]})
        else:
            os.startfile(site["url"])
        return {"ok": True, "message": f"Opening {site['name']}"}

    if a == "ui.hello":
        mode = "full screen" if msg.get("fullscreen") else "with browser bars"
        return {"ok": True, "message": f"tablet screen {msg.get('w')}x{msg.get('h')} @{msg.get('dpr')}x ({mode})"}

    if a == "eq.set":
        state = eq.clean(CFG.get("eq"))
        if "gains" in msg:
            state["gains"] = msg["gains"]
            state["preset"] = "Custom"
        if msg.get("preset") in eq.PRESETS:
            state["preset"] = msg["preset"]
            state["gains"] = list(eq.PRESETS[msg["preset"]])
        if "enabled" in msg:
            state["enabled"] = bool(msg["enabled"])
        CFG["eq"] = eq.clean(state)
        save_config()
        applied, note = eq.apply(CFG["eq"])
        res = {"ok": True, "eq": eq.info(CFG["eq"]), "applied": applied}
        if note:
            res["note"] = note
        return res

    if a == "dev.refresh":
        dev_github.refresh_soon()
        return {"ok": True, "message": "Refreshing from GitHub"}
    if a == "dev.open_url":
        open_url(msg.get("url", ""))
        return {"ok": True, "message": "Opening in Firefox"}
    if a == "dev.open_repo":
        return {"ok": True, "message": open_repo(str(msg.get("repo", "")), msg.get("where", "browser"))}

    if a == "config.add_button":
        b = clean_button(msg)
        b["id"] = "app" + format(int(time.time() * 1000), "x")
        CFG["apps"].append(b); save_config()
        return {"ok": True, "message": f"{b['name']} added", "apps": CFG["apps"]}
    if a == "config.update_button":
        app = find_app(msg.get("id"))
        b = clean_button(msg)
        app.update(b)
        if "process" in app and msg.get("path") != app.get("path"):
            app.pop("process", None)
        save_config()
        return {"ok": True, "message": f"{b['name']} saved", "apps": CFG["apps"]}
    if a == "config.remove_button":
        app = find_app(msg.get("id"))
        CFG["apps"].remove(app); save_config()
        return {"ok": True, "message": f"{app['name']} removed", "apps": CFG["apps"]}

    return {"ok": False, "message": f"'{a}' isn't hooked up yet"}


# ---------------------------------------------------------------- http

QUIET = {"volume.set", "brightness.set", "eq.set"}
STATIC_FILES = {
    "/manifest.json": ("manifest.json", "application/manifest+json"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}


class Handler(BaseHTTPRequestHandler):
    timeout = 10  # drop idle or half-open connections instead of waiting forever

    seen = set()

    def log_message(self, fmt, *args):
        pass  # actions are printed below instead

    def parse_request(self):
        ok = super().parse_request()
        ip = self.client_address[0]
        if ip not in Handler.seen:
            Handler.seen.add(ip)
            print(time.strftime("%H:%M:%S"), "new device connected from", ip,
                  "-", self.headers.get("User-Agent", "?")[:90] if ok else "bad request", flush=True)
        return ok

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj).encode(), "application/json")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/state":
            com_init()
            with LOCK:
                s = state()
            return self._json(s)
        if path == "/api/media/art":
            from urllib.parse import parse_qs, urlparse
            sid = (parse_qs(urlparse(self.path).query).get("id") or [""])[0]
            ctype, data = MEDIA.art(sid)
            if not data:
                return self._json({"ok": False, "message": "No artwork"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400")  # URL carries a version, so it can cache
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/eq":
            return self._json(eq.info(CFG.get("eq")))
        if path == "/api/dev":
            return self._json(dev_github.snapshot())
        if path == "/api/config":
            listed = [{**s, "logo": site_icons.get(s["id"])[1] is not None} for s in sites()]
            more = [{"id": a["id"], "name": a["name"], "logo": app_icons.get(a["id"]) is not None}
                    for a in CFG.get("more_apps") or []]
            return self._json({"apps": CFG["apps"], "sites": listed, "more_apps": more,
                               "power_enabled": bool(CFG.get("power_enabled"))})
        if path == "/api/app-icon":
            from urllib.parse import parse_qs, urlparse
            data = app_icons.get((parse_qs(urlparse(self.path).query).get("id") or [""])[0])
            if not data:
                return self._json({"ok": False, "message": "No logo"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=604800")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/site-icon":
            from urllib.parse import parse_qs, urlparse
            sid = (parse_qs(urlparse(self.path).query).get("id") or [""])[0]
            ctype, data = site_icons.get(sid)
            if not data:
                return self._json({"ok": False, "message": "No logo"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=604800")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
            return
        if path in ("/", "/index.html"):
            return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path in STATIC_FILES:
            name, ctype = STATIC_FILES[path]
            return self._send(200, (STATIC / name).read_bytes(), ctype)
        self._json({"ok": False, "message": "Not found"}, 404)

    def do_POST(self):
        if self.path.split("?")[0] != "/api/action":
            return self._json({"ok": False, "message": "Not found"}, 404)
        try:
            n = int(self.headers.get("Content-Length", 0))
            msg = json.loads(self.rfile.read(n) or b"{}")
            com_init()
            with LOCK:
                res = handle(msg)
        except ActionError as e:
            msg, res = locals().get("msg", {}), {"ok": False, "message": str(e)}
        except Exception as e:
            msg, res = locals().get("msg", {}), {"ok": False, "message": f"Error: {e}"}
        action = msg.get("action", "?") if isinstance(msg, dict) else "?"
        if action not in QUIET or not res.get("ok"):
            print(time.strftime("%H:%M:%S"), action, "->", res.get("message", "ok"), flush=True)
        self._json(res)


def enable_efficiency_mode():
    """Windows 11 'Efficiency mode' (the green leaf in Task Manager):
    EcoQoS power throttling plus idle priority, so the server sips CPU and battery."""
    class POWER_THROTTLING_STATE(ctypes.Structure):
        _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]

    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.SetProcessInformation.restype = wintypes.BOOL
    k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.SetPriorityClass.restype = wintypes.BOOL
    proc = k32.GetCurrentProcess()
    state = POWER_THROTTLING_STATE(1, 0x1, 0x1)  # PROCESS_POWER_THROTTLING_EXECUTION_SPEED on
    throttled = k32.SetProcessInformation(proc, 4, ctypes.byref(state), ctypes.sizeof(state))  # ProcessPowerThrottling
    low_prio = k32.SetPriorityClass(proc, 0x40)  # IDLE_PRIORITY_CLASS
    return bool(throttled and low_prio)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent; picks the LAN interface
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    port = int(os.environ.get("TABDECK_PORT", CFG.get("port", 8765)))
    if psutil:
        psutil.cpu_percent(interval=None)  # prime the CPU counter
    dev_github.start(lambda: CFG.get("dev") or {})
    global SITE_TABS
    SITE_TABS = browser_tabs.OpenTabsWatcher(sites)
    site_icons.warm(sites())
    app_icons.warm(CFG.get("more_apps") or [])
    httpd = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    httpd.daemon_threads = True
    print("TabDeck is running.", flush=True)
    print(f"  On this PC:      http://localhost:{port}", flush=True)
    print(f"  On your tablet:  http://{lan_ip()}:{port}", flush=True)
    print(f"  Power keys: {'ON' if CFG.get('power_enabled') else 'test mode (set power_enabled in config.json)'}", flush=True)
    if CFG.get("efficiency_mode", True):
        print(f"  Efficiency mode: {'on' if enable_efficiency_mode() else 'could not be turned on'}", flush=True)
    missing = [n for n, m in (("psutil", psutil), ("screen-brightness-control", sbc), ("pycaw", AudioUtilities)) if m is None]
    if missing:
        print("  Missing libraries:", ", ".join(missing), flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
