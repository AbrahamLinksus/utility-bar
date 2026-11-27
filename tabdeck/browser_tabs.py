"""Switch to a tab that is already open in Firefox.

Uses Windows UI Automation to read Firefox's tab strip (the same information a
screen reader sees), so no browser extension is needed. Tabs are matched by
their page title. Private-browsing windows are never read or touched.
"""
import ctypes
import re
import threading
import time

try:
    import uiautomation as auto
except ImportError:
    auto = None

user32 = ctypes.windll.user32

DEFAULT_SITES = [
    # Netflix and YouTube only publish small icons on their own sites, so TabDeck ships vector versions.
    {"id": "netflix", "name": "Netflix", "icon": "film", "match": r"netflix", "url": "https://www.netflix.com",
     "icon_file": "static/logos/netflix.svg"},
    {"id": "youtube", "name": "YouTube", "icon": "video", "match": r"(^|\s[-–]\s)youtube( music)?$", "url": "https://www.youtube.com",
     "icon_file": "static/logos/youtube.svg"},
    {"id": "github", "name": "GitHub", "icon": "git", "match": r"github", "url": "https://github.com", "logo_invert": True},
    {"id": "linkedin", "name": "LinkedIn", "icon": "briefcase", "match": r"linkedin", "url": "https://www.linkedin.com",
     "icon_url": "https://static.licdn.com/aero-v1/sc/h/akt4ae504epesldzj74dzred8"},
    {"id": "claude", "name": "Claude", "icon": "chat", "match": r"(^|\s[-–]\s)claude$", "url": "https://claude.ai"},
    {"id": "mail", "name": "Mail", "icon": "mail", "match": r"gmail|inbox|outlook|proton\s?mail|\bmail\b", "url": "https://mail.google.com",
     "icon_url": "https://ssl.gstatic.com/ui/v1/icons/mail/rfr/gmail.ico"},
]


def _firefox_tabs():
    """(window, tab) pairs for every tab in normal (non-private) Firefox windows."""
    out = []
    for w in auto.GetRootControl().GetChildren():
        if w.ClassName != "MozillaWindowClass" or "Private Browsing" in (w.Name or ""):
            continue
        strip = w.TabControl(AutomationId="tabbrowser-tabs", searchDepth=4)
        if not strip.Exists(0, 0):
            continue
        for t in strip.GetChildren():
            if t.ControlTypeName == "TabItemControl":
                out.append((w, t))
    return out


def _bring_to_front(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    # Windows only lets the foreground app hand focus over; a tap of Alt unlocks it.
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    user32.SetForegroundWindow(hwnd)


def focus(site):
    """Select the first open tab matching the site and bring its window forward.
    Returns the tab's title, or None when no such tab is open."""
    if auto is None:
        raise RuntimeError("Tab switching needs the uiautomation library")
    rx = re.compile(site["match"], re.I)
    with auto.UIAutomationInitializerInThread():
        for w, t in _firefox_tabs():
            title = t.Name or ""
            if rx.search(title):
                try:
                    t.GetSelectionItemPattern().Select()
                except Exception:
                    t.Click(simulateMove=False)
                _bring_to_front(w.NativeWindowHandle)
                return title
    return None


class OpenTabsWatcher:
    """Keeps a small set of which sites currently have an open tab (for the dot on each key)."""

    def __init__(self, get_sites, every=4.0):
        self.get_sites, self.every = get_sites, every
        self.open = set()
        if auto is not None:
            threading.Thread(target=self._run, daemon=True, name="browser-tabs").start()

    def _run(self):
        with auto.UIAutomationInitializerInThread():
            while True:
                try:
                    titles = [t.Name or "" for _, t in _firefox_tabs()]
                    found = set()
                    for s in self.get_sites():
                        rx = re.compile(s["match"], re.I)
                        if any(rx.search(x) for x in titles):
                            found.add(s["id"])
                    self.open = found
                except Exception:
                    pass
                time.sleep(self.every)
