"""10-band equalizer for TabDeck.

Windows has no built-in system-wide equalizer, so TabDeck drives Equalizer APO
(free, https://sourceforge.net/projects/equalizerapo/). APO re-reads its config
folder the moment a file changes, so writing our filter file applies the EQ live.

TabDeck owns one file, `tabdeck-eq.txt`, in APO's config folder and adds a single
`Include: tabdeck-eq.txt` line to APO's `config.txt`. Nothing else is touched.
Settings are kept in TabDeck's config.json, so they survive without APO too.
"""
import os
import winreg
from pathlib import Path

BANDS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]  # Hz, one per octave
Q = 1.41  # one-octave-wide peaking filters
MAX_DB = 12.0
OUR_FILE = "tabdeck-eq.txt"
INCLUDE_LINE = f"Include: {OUR_FILE}"

PRESETS = {
    "Flat":         [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    "Bass boost":   [6, 5, 4, 2, 0, 0, 0, 0, 0, 0],
    "Bass cut":     [-6, -5, -4, -2, 0, 0, 0, 0, 0, 0],
    "Vocal":        [-2, -2, -1, 1, 3, 4, 3, 1, 0, -1],
    "Treble boost": [0, 0, 0, 0, 0, 1, 2, 4, 5, 6],
    "Loudness":     [5, 4, 2, 0, -1, -1, 0, 2, 4, 5],
    "Rock":         [4, 3, 1, -1, -2, -1, 1, 3, 4, 4],
    "Electronic":   [5, 4, 1, 0, -2, 1, 0, 2, 4, 5],
}
DEFAULT = {"enabled": True, "gains": [0.0] * 10, "preset": "Flat"}


def config_dir():
    """Equalizer APO's config folder, or None when APO isn't installed."""
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\EqualizerAPO", 0,
                                winreg.KEY_READ | view) as k:
                path, _ = winreg.QueryValueEx(k, "ConfigPath")
                if path and Path(path).is_dir():
                    return Path(path)
        except OSError:
            pass
    fallback = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "EqualizerAPO" / "config"
    return fallback if fallback.is_dir() else None


def clean(state):
    s = {**DEFAULT, **(state or {})}
    gains = list(s.get("gains") or [])[:10] + [0.0] * (10 - len(s.get("gains") or []))
    s["gains"] = [round(max(-MAX_DB, min(MAX_DB, float(g))), 1) for g in gains]
    s["enabled"] = bool(s.get("enabled", True))
    s["preset"] = s.get("preset") if s.get("preset") in PRESETS else "Custom"
    if s["preset"] != "Custom" and s["gains"] != [float(g) for g in PRESETS[s["preset"]]]:
        s["preset"] = "Custom"
    return s


def filter_text(state):
    lines = ["# Written by TabDeck from the tablet. Changes made here are overwritten."]
    if not state["enabled"] or not any(state["gains"]):
        lines.append("# Equalizer is off (or flat).")
        return "\n".join(lines) + "\n"
    # Lower overall level by the biggest boost so loud songs don't clip.
    lines.append(f"Preamp: {-max(0.0, max(state['gains'])):.1f} dB")
    for i, (hz, g) in enumerate(zip(BANDS, state["gains"]), 1):
        lines.append(f"Filter {i}: ON PK Fc {hz} Hz Gain {g:.1f} dB Q {Q}")
    return "\n".join(lines) + "\n"


def apply(state):
    """Write the filters for APO. Returns (applied, message)."""
    folder = config_dir()
    if folder is None:
        return False, "Equalizer APO isn't installed, so the EQ is saved but not heard yet."
    try:
        (folder / OUR_FILE).write_text(filter_text(state), encoding="utf-8")
        main = folder / "config.txt"
        text = main.read_text(encoding="utf-8", errors="ignore") if main.exists() else ""
        if INCLUDE_LINE.lower() not in text.lower():
            with open(main, "a", encoding="utf-8") as f:
                f.write(("" if text.endswith("\n") or not text else "\n") + INCLUDE_LINE + "\n")
        return True, None
    except PermissionError:
        return False, f"Windows won't let TabDeck write to {folder}. Give your user write access to that folder."
    except OSError as e:
        return False, f"Couldn't write the EQ file: {e}"


def info(state):
    folder = config_dir()
    return {"bands": BANDS, "max_db": MAX_DB, "presets": PRESETS, "available": folder is not None, **clean(state)}
