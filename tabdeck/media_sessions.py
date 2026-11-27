"""Every app that plays media on Windows (browser tabs with YouTube or Netflix,
Spotify, Amazon Music, VLC, ...) registers with Windows' media controls, the same
list that powers the media pop-up over the volume flyout. This module reads that
list and controls each source.

All Windows calls run on one background thread with its own asyncio loop.
"""
import asyncio
import hashlib
import re
import threading
import time
from datetime import datetime, timezone

try:
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as Manager,
    )
    from winrt.windows.storage.streams import Buffer, InputStreamOptions
except ImportError:  # library missing: TabDeck falls back to media keys
    Manager = None

STATUS = {0: "closed", 1: "opened", 2: "changing", 3: "stopped", 4: "playing", 5: "paused"}

# Where a session comes from: (pattern in the Windows app id, app name)
APPS = [
    (r"chrome", "Chrome"), (r"msedge|microsoftedge", "Edge"), (r"firefox|^[0-9A-F]{16}$", "Firefox"),
    (r"brave", "Brave"), (r"opera", "Opera"), (r"spotify", "Spotify"), (r"amazon", "Amazon Music"),
    (r"netflix", "Netflix"), (r"vlc", "VLC"), (r"zunemusic|mediaplayer", "Media Player"),
    (r"applemusic|itunes", "Apple Music"), (r"youtube", "YouTube"), (r"primevideo", "Prime Video"),
]
# Which site a browser tab is playing, from the end of its title: (title suffix, site name)
SITES = [
    (r"\s[-–|]\s*YouTube Music$", "YouTube Music"), (r"\s[-–|]\s*YouTube$", "YouTube"),
    (r"\s[-–|]\s*Netflix$", "Netflix"), (r"\s[-–|]\s*Prime Video$", "Prime Video"),
    (r"\s[-–|]\s*Amazon Music$", "Amazon Music"), (r"\s[-–|]\s*Twitch$", "Twitch"),
    (r"\s[-–|]\s*SoundCloud$", "SoundCloud"), (r"\s[-–|]\s*Disney\+.*$", "Disney+"),
    (r"\s[-–|]\s*JioHotstar$|\s[-–|]\s*Hotstar$", "Hotstar"), (r"\s[-–|]\s*Spotify$", "Spotify"),
]
BROWSERS = {"Chrome", "Edge", "Firefox", "Brave", "Opera"}


def app_name(aumid):
    for pat, name in APPS:
        if re.search(pat, aumid, re.I):
            return name
    tail = re.split(r"[!\\/.]", aumid)[-1] or aumid
    return tail[:24]


def split_site(title):
    title = re.sub(r"^\(\d+\+?\)\s*", "", title or "")  # "(265) Video" -> unread-notification count
    for pat, site in SITES:
        if re.search(pat, title or "", re.I):
            return re.sub(pat, "", title, flags=re.I).strip(), site
    return title, None


def _seconds(td):
    try:
        return td.total_seconds()
    except AttributeError:
        return 0.0


class MediaSessions:
    def __init__(self):
        self.available = Manager is not None
        self.sessions = []        # list of dicts for the tablet
        self.current = None       # id of the session Windows considers current
        self.error = None
        self._art = {}            # session id -> (version, content_type, bytes)
        self._timeline = {}       # session id -> (title, position, duration, monotonic time, playing)
        self._loop = None
        self._mgr = None
        self._lock = threading.Lock()
        if self.available:
            threading.Thread(target=self._run, daemon=True, name="media-sessions").start()

    # ---------- background loop ----------
    def _run(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._main())

    async def _main(self):
        while True:
            try:
                if self._mgr is None:
                    self._mgr = await Manager.request_async()
                await self._refresh()
                self.error = None
            except Exception as e:
                self.error = str(e)
                self._mgr = None
            await asyncio.sleep(1)

    def _list(self):
        """Live sessions with a stable id: app id plus its position among same-app sessions."""
        out, seen = [], {}
        for s in self._mgr.get_sessions():
            aumid = s.source_app_user_model_id or "unknown"
            n = seen.get(aumid, 0)
            seen[aumid] = n + 1
            out.append((f"{aumid}#{n}", s))
        return out

    async def _refresh(self):
        cur = self._mgr.get_current_session()
        cur_aumid = cur.source_app_user_model_id if cur else None
        result, current = [], None
        for sid, s in self._list():
            try:
                props = await s.try_get_media_properties_async()
            except Exception:
                continue
            pb = s.get_playback_info()
            c = pb.controls
            tl = s.get_timeline_properties()
            status = STATUS.get(int(pb.playback_status), "unknown")
            if status == "closed":
                continue
            app = app_name(s.source_app_user_model_id or "")
            title, site = split_site(props.title or "")
            duration = _seconds(tl.end_time) - _seconds(tl.start_time)
            position = _seconds(tl.position)
            now = time.monotonic()
            if duration > 0:
                if status == "playing":
                    try:
                        position += (datetime.now(timezone.utc) - tl.last_updated_time).total_seconds()
                    except Exception:
                        pass
                self._timeline[sid] = (props.title, position, duration, now, status == "playing")
            else:
                # Browsers often report an empty timeline between updates: reuse the last good one.
                last = self._timeline.get(sid)
                if last and last[0] == props.title:
                    _, pos0, duration, t0, was_playing = last
                    position = pos0 + ((now - t0) if was_playing else 0)
                    self._timeline[sid] = (props.title, position, duration, now, status == "playing")
            seek_ok = bool(c.is_playback_position_enabled) or (duration > 0 and sid in self._timeline)
            item = {
                "id": sid, "app": app, "site": site, "is_browser": app in BROWSERS,
                "title": title or "Unknown", "artist": props.artist or props.album_artist or "",
                "album": props.album_title or "", "status": status,
                "position": max(0.0, min(position, duration)) if duration > 0 else None,
                "duration": duration if duration > 0 else None,
                "can": {"play_pause": bool(c.is_play_pause_toggle_enabled or c.is_play_enabled or c.is_pause_enabled),
                        "next": bool(c.is_next_enabled), "previous": bool(c.is_previous_enabled),
                        "seek": seek_ok and duration > 0},
                "art": None,
            }
            await self._load_art(sid, props, item)
            result.append(item)
            if current is None and s.source_app_user_model_id == cur_aumid:
                current = sid
        # Playing sessions first, then the rest
        result.sort(key=lambda x: (x["status"] != "playing", x["id"] != current))
        with self._lock:
            self.sessions = result
            self.current = current or (result[0]["id"] if result else None)
            live = {x["id"] for x in result}
            for store in (self._art, self._timeline):
                for k in list(store):
                    if k not in live:
                        del store[k]

    async def _load_art(self, sid, props, item):
        key = hashlib.md5(f"{sid}|{props.title}|{props.artist}".encode()).hexdigest()[:10]
        have = self._art.get(sid)
        if have and have[0] == key:
            item["art"] = key if have[2] else None
            return
        data, ctype = b"", "image/png"
        if props.thumbnail is not None:
            try:
                stream = await props.thumbnail.open_read_async()
                size = int(stream.size)
                if 0 < size < 3_000_000:
                    buf = Buffer(size)
                    got = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
                    data = bytes(memoryview(got))[: got.length]
                    ctype = stream.content_type or "image/png"
            except Exception:
                data = b""
        self._art[sid] = (key, ctype, data)
        item["art"] = key if data else None

    # ---------- used by the server ----------
    def snapshot(self):
        with self._lock:
            return {"available": self.available, "sessions": list(self.sessions),
                    "current": self.current, "error": self.error}

    def art(self, sid):
        with self._lock:
            v = self._art.get(sid)
        return (v[1], v[2]) if v and v[2] else (None, None)

    def has_sessions(self):
        with self._lock:
            return bool(self.sessions)

    def control(self, sid, cmd, arg=None):
        if not self.available or self._loop is None:
            return False
        fut = asyncio.run_coroutine_threadsafe(self._control(sid, cmd, arg), self._loop)
        return fut.result(timeout=5)

    async def _control(self, sid, cmd, arg):
        if self._mgr is None:
            return False
        sessions = dict(self._list())
        s = sessions.get(sid) if sid else None
        if s is None:
            s = self._mgr.get_current_session()
        if s is None:
            return False
        if cmd == "play_pause":
            ok = await s.try_toggle_play_pause_async()
        elif cmd == "next":
            ok = await s.try_skip_next_async()
        elif cmd == "previous":
            ok = await s.try_skip_previous_async()
        elif cmd == "seek":
            # Use our tracked position: the reported one can be stale or empty.
            known = next((x for x in self.sessions if x["id"] == sid), None)
            base = known["position"] if known and known.get("position") is not None else _seconds(s.get_timeline_properties().position)
            target = max(0.0, base + float(arg or 0))
            ok = await s.try_change_playback_position_async(int(target * 10_000_000))
        else:
            return False
        await asyncio.sleep(0.15)
        await self._refresh()
        return bool(ok)
