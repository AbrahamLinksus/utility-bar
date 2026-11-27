# TabDeck

A stream-deck style control surface for a Windows PC, shown full screen on a tablet.
A small Python server runs on the PC; the tablet opens its page over home Wi-Fi.

![Home, full screen](docs/screenshots/home-fullscreen.png)

## What it does

- **Knobs** for volume and brightness. Hold the volume knob (or tap **EQ**) for a 10-band equalizer, which drives [Equalizer APO](https://sourceforge.net/projects/equalizerapo/).
- **Apps**: launch or focus Firefox, Orca, Claude Code and File Explorer, with a dot for running apps.
- **Sites**: Netflix, YouTube, GitHub, LinkedIn, Claude and Mail switch to the tab that is already open in Firefox (hold to open a new one). Private windows are never read.
- **Media**: whatever is playing anywhere in Windows (YouTube, Netflix, Spotify, Amazon Music...), with play/pause, next, previous and seek.
- **Quick controls**: screenshot, snip, show desktop, and a swipe pad for virtual desktops (swipe to switch, tap for Task View, hold for a new desktop).
- **Power**: lock, sleep, sign out, and shut down / restart with a 10-second **Undo** countdown.
- **Bottom row**: less-used apps with their full-colour logos.
- **Dev page**: your GitHub pull requests with CI status, review requests and repo tiles, via the signed-in GitHub CLI.

| Short screen (browser bars showing) | Dev page |
|---|---|
| ![Home with browser bars](docs/screenshots/home-with-browser-bars.png) | ![Dev page](docs/screenshots/dev-page.png) |

App logos are pulled at full resolution from each app (or its website) and trimmed so they all match:

![App logos](docs/screenshots/app-logos.png)

## Run it

```powershell
cd tabdeck
powershell -ExecutionPolicy Bypass -File install-startup.ps1
```

This creates the Python environment, installs `requirements.txt` and registers a **TabDeck** scheduled task that keeps the server running:

- starts at sign-in, and checks every 5 minutes that it's still alive (never a second copy)
- a small supervisor (`run.pyw`) restarts the server within 5 seconds if it ever stops
- runs on battery with no time limit, in Windows efficiency mode

Then open `http://<your-pc-ip>:8765` on the tablet. Remove it with `install-startup.ps1 -Remove`.

Apps, sites and settings live in `tabdeck/config.json`. Power keys only act when `"power_enabled": true`.
