"""Full-colour logos for the bottom row of apps, at the highest quality available.

Sources, best one wins (largest image):
  "exe":  the icon built into a program (Steam, VS Code, Chrome... usually 256x256)
  "appx": a Microsoft Store app's logo files (Settings, Notepad, Nahimic)
  "url":  the app's website, for programs whose built-in icon is small (TLauncher)
Saved as PNG in cache/app-icons/.
"""
import io
import os
import re
import subprocess
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

CACHE = Path(__file__).resolve().parent / "cache" / "app-icons"
NO_WINDOW = 0x08000000


def _png(im):
    """Trim the empty border some logos ship with, then centre on a square with a 4% margin,
    so every logo in the row looks the same size."""
    from PIL import Image
    im = im.convert("RGBA")
    box = im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    if box:
        im = im.crop(box)
    side = int(max(im.size) * 1.08)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.alpha_composite(im, ((side - im.width) // 2, (side - im.height) // 2))
    out = io.BytesIO()
    canvas.save(out, "PNG")
    return out.getvalue()


def _from_exe(path):
    from icoextract import IconExtractor
    from PIL import Image
    im = Image.open(IconExtractor(os.path.expandvars(path)).get_icon(num=0))
    size = max(im.ico.sizes(), key=lambda s: s[0] * s[1])
    return min(size), _png(im.ico.getimage(size))


def _from_appx(name):
    from PIL import Image
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"(Get-AppxPackage -Name '{name}' | Select-Object -First 1).InstallLocation"],
                       capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
    root = Path(r.stdout.strip())
    if not (root / "AppxManifest.xml").exists():
        return None
    xml = (root / "AppxManifest.xml").read_text(encoding="utf-8", errors="ignore")
    logos = set(re.findall(r'(?:Square44x44Logo|Square150x150Logo|Logo)="([^"]+\.png)"', xml))
    best = None
    for logo in logos:
        folder, stem = (root / logo).parent, Path(logo).stem
        for f in folder.glob(f"{stem}*.png"):
            n = f.name.lower()
            if "lightunplated" in n or "contrast" in n:  # variants meant for light/high-contrast themes
                continue
            try:
                im = Image.open(f)
            except Exception:
                continue
            score = min(im.size) + (5 if "unplated" in n else 0)  # prefer logos without a tile plate
            if best is None or score > best[0]:
                best = (score, f)
    if not best:
        return None
    im = Image.open(best[1]).convert("RGBA")
    box = im.getchannel("A").getbbox()
    visible = min((box[2] - box[0], box[3] - box[1])) if box else min(im.size)
    return visible, _png(im)  # score by the logo's visible size, not its padded canvas


def _from_url(url):
    import site_icons
    tmp = {"id": "_tmp", "url": url}
    best = None
    for u in site_icons._candidates(tmp):
        try:
            data, _ = site_icons._get(u)
        except Exception:
            continue
        m = site_icons._measure(data)
        if m and m[2] == "image/png" and (best is None or m[0] > best[0]):
            best = (m[0], m[1])
    if best:
        from PIL import Image
        best = (best[0], _png(Image.open(io.BytesIO(best[1]))))
    return best


def fetch(app):
    """Try every source the app lists, keep the largest logo."""
    CACHE.mkdir(parents=True, exist_ok=True)
    src = app.get("logo") or {}
    best = None
    for kind, fn in (("exe", _from_exe), ("appx", _from_appx), ("url", _from_url)):
        if not src.get(kind):
            continue
        try:
            got = fn(src[kind])
        except Exception:
            got = None
        if got and (best is None or got[0] > best[0]):
            best = got
    if not best:
        return None
    (CACHE / f"{app['id']}.png").write_bytes(best[1])
    (CACHE / f"{app['id']}.size").write_text(str(best[0]))
    return best[0]


def get(app_id):
    if not re.fullmatch(r"[\w-]{1,40}", app_id or ""):
        return None
    f = CACHE / f"{app_id}.png"
    return f.read_bytes() if f.exists() else None


def warm(apps):
    def run():
        for a in apps:
            if get(a["id"]) is None:
                fetch(a)
    threading.Thread(target=run, daemon=True, name="app-icons").start()
