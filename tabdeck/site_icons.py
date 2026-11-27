"""Real logos for the Sites keys.

Fetches each site's own icon (the one browsers show on the tab) once, from the
site itself, and keeps a copy in cache/site-icons/ so the tablet loads it
instantly afterwards. A site can name an exact image with "icon_url" in config.
"""
import re
import threading
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

CACHE = Path(__file__).resolve().parent / "cache" / "site-icons"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) TabDeck/1.0"}
TYPES = {b"\x89PNG": "image/png", b"\x00\x00\x01\x00": "image/x-icon", b"GIF8": "image/gif",
         b"<svg": "image/svg+xml", b"<?xm": "image/svg+xml", b"RIFF": "image/webp", b"\xff\xd8\xff": "image/jpeg"}


def _get(url, limit):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read(limit), r.geturl()


def _kind(data):
    for magic, ctype in TYPES.items():
        if data.startswith(magic):
            return ctype
    return None


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        a = dict(attrs)
        rel = (a.get("rel") or "").lower()
        if "icon" in rel and a.get("href"):
            size = max([int(n) for n in re.findall(r"(\d+)x\d+", a.get("sizes") or "")] or [0])
            score = size + (500 if "apple-touch" in rel else 0) + (50 if (a.get("type") or "").endswith("png") else 0)
            self.found.append((score, a["href"]))


def _candidates(site):
    if site.get("icon_url"):
        yield site["icon_url"]
    try:
        html, final = _get(site["url"], 400_000)
        p = _Links()
        p.feed(html.decode("utf-8", errors="ignore"))
        for _, href in sorted(p.found, reverse=True):
            yield urljoin(final, href)
        yield urljoin(final, "/favicon.ico")
    except Exception:
        pass
    yield urljoin(site["url"], "/favicon.ico")


def fetch(site):
    """Download and cache one site's logo. Returns True when a usable image was saved."""
    CACHE.mkdir(parents=True, exist_ok=True)
    for url in _candidates(site):
        try:
            data, _ = _get(url, 500_000)
        except Exception:
            continue
        ctype = _kind(data[:5])
        if ctype and len(data) > 60:
            (CACHE / f"{site['id']}.img").write_bytes(data)
            (CACHE / f"{site['id']}.type").write_text(ctype)
            return True
    return False


def get(site_id):
    """(content_type, bytes) for a cached logo, or (None, None)."""
    if not re.fullmatch(r"[\w-]{1,40}", site_id or ""):
        return None, None
    img, typ = CACHE / f"{site_id}.img", CACHE / f"{site_id}.type"
    if img.exists() and typ.exists():
        return typ.read_text().strip(), img.read_bytes()
    return None, None


def warm(sites):
    """Fetch any logos not cached yet, in the background."""
    def run():
        for s in sites:
            if get(s["id"])[1] is None:
                fetch(s)
    threading.Thread(target=run, daemon=True, name="site-icons").start()
