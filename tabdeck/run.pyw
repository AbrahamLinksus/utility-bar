"""TabDeck supervisor: keeps server.py running.

Started by the "TabDeck" scheduled task. If the server stops for any reason,
it is started again 5 seconds later. Runs with no window (pythonw).
"""
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PYTHONW = ROOT / ".venv" / "Scripts" / "pythonw.exe"
LOG = ROOT / "tabdeck.log"
NO_WINDOW = 0x08000000


def note(text):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + text + "\n")
    except OSError:
        pass


def main():
    quick_exits = 0
    while True:
        started = time.time()
        proc = subprocess.Popen([str(PYTHONW), str(ROOT / "server.py")], cwd=str(ROOT), creationflags=NO_WINDOW)
        code = proc.wait()
        ran = time.time() - started
        # A server that dies straight away (port taken, broken config) is retried more slowly.
        quick_exits = quick_exits + 1 if ran < 10 else 0
        wait = 5 if quick_exits < 3 else 60
        note(f"supervisor: server stopped (exit code {code}) after {int(ran)} s, restarting in {wait} s")
        time.sleep(wait)


if __name__ == "__main__":
    main()
