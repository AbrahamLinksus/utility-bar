"""Real logos for the Sites keys, at the highest quality each site offers.

For each site, every icon it publishes is considered: <link rel=icon> and
apple-touch-icon tags, the icons in its web app manifest, and the usual
well-known paths. Each candidate is downloaded and measured, and the largest wins
(a vector SVG beats any bitmap). ICO files are converted to their largest frame.
Results are cached in cache/site-icons/. A site can force an image with "icon_url".
"""
import io
import json
import re
import threading
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

CACHE = Path(__file__).resolve().parent / "cache" / "site-icons"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36 TabDeck/1.0"}
VERSION = "2"  # bump to re-fetch everything at the new quality rules


def _get(url, limit=2_000_000):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read(limit), r.geturl()


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.icons, self.manifest = [], None

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        a = dict(attrs)
        rel = (a.get("rel") or "").lower().split()
        href = a.get("href")
        if not href:
            return
        if "manifest" in rel:
            self.manifest = href
        elif ("icon" in rel or "apple-touch-icon" in rel) and "mask-icon" not in rel:
            self.icons.append(href)


def _measure(data):
    """(score, png_or_svg_bytes, content_type) for an icon file, or None if unusable."""
    head = data[:256].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in data[:2000].lower()):
        return 10_000, data, "image/svg+xml"
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        if im.format == "ICO":
            size = max(im.ico.sizes(), key=lambda s: s[0] * s[1])
            im = im.ico.getimage(size)
        im = im.convert("RGBA")
        out = io.BytesIO()
        im.save(out, "PNG")
        return min(im.size), out.getvalue(), "image/png"
    except Exception:
        return None


def _candidates(site):
    if site.get("icon_url"):
        yield site["icon_url"]
    base = site["url"]
    try:
        html, final = _get(base, 600_000)
        p = _Links()
        p.feed(html.decode("utf-8", errors="ignore"))
        for href in p.icons:
            yield urljoin(final, href)
        if p.manifest:
            try:
                man, mfinal = _get(urljoin(final, p.manifest), 300_000)
                for ic in json.loads(man.decode("utf-8", errors="ignore")).get("icons", []):
                    if ic.get("src") and "monochrome" not in (ic.get("purpose") or ""):
                        yield urljoin(mfinal, ic["src"])
            except Exception:
                pass
        base = final
    except Exception:
        pass
    for path in ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/favicon.svg", "/favicon.ico"):
        yield urljoin(base, path)


def fetch(site):
    """Download every candidate, keep the largest. Returns True when something was saved."""
    CACHE.mkdir(parents=True, exist_ok=True)
    best, seen = None, set()
    # A logo bundled with TabDeck (static/logos/...) is vector and always wins.
    if site.get("icon_file"):
        local = Path(__file__).resolve().parent / site["icon_file"]
        if local.exists():
            best = _measure(local.read_bytes())
    for url in ([] if best and best[0] >= 10_000 else _candidates(site)):
        if url in seen or len(seen) >= 14:
            continue
        seen.add(url)
        try:
            data, _ = _get(url)
        except Exception:
            continue
        m = _measure(data)
        if m and (best is None or m[0] > best[0]):
            best = m
        if best and best[0] >= 10_000:
            break
    if not best:
        return False
    # Never swap a better logo for a worse one (a site can fail to answer on a given day).
    ver = CACHE / f"{site['id']}.ver"
    if ver.exists() and get(site["id"])[1] is not None:
        try:
            old = int(ver.read_text().split(":")[1])
            if old > best[0]:
                ver.write_text(f"{VERSION}:{old}")
                return True
        except (IndexError, ValueError):
            pass
    (CACHE / f"{site['id']}.img").write_bytes(best[1])
    (CACHE / f"{site['id']}.type").write_text(best[2])
    (CACHE / f"{site['id']}.ver").write_text(f"{VERSION}:{best[0]}")
    return True


def get(site_id):
    """(content_type, bytes) for a cached logo, or (None, None)."""
    if not re.fullmatch(r"[\w-]{1,40}", site_id or ""):
        return None, None
    img, typ = CACHE / f"{site_id}.img", CACHE / f"{site_id}.type"
    if img.exists() and typ.exists():
        return typ.read_text().strip(), img.read_bytes()
    return None, None


def _current(site_id):
    v = CACHE / f"{site_id}.ver"
    return v.exists() and v.read_text().split(":")[0] == VERSION


def warm(sites):
    """Fetch logos that are missing or were saved under older quality rules, in the background."""
    def run():
        for s in sites:
            if get(s["id"])[1] is None or not _current(s["id"]):
                fetch(s)
    threading.Thread(target=run, daemon=True, name="site-icons").start()
