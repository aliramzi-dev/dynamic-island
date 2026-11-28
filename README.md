<p align="center"><img src="docs/icon.png" width="128" alt="Dynamic icon"></p>
<h1 align="center">Dynamic</h1>
<p align="center"><b>A Dynamic Island for Windows</b></p>
<p align="center">
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?logo=windows" alt="Windows 10/11">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/UI-PySide6-41CD52?logo=qt&logoColor=white" alt="PySide6">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="MIT">
  <img src="https://img.shields.io/github/v/release/aliramzi-dev/dynamic-island" alt="release">
</p>
<p align="center"><img src="docs/screenshots/quick-settings-dark.png" width="380" alt="Quick settings panel"></p>

## What it is

Dynamic puts a notch at the top of your screen. Closed, it shows the clock and a few status icons. Click it and it morphs (on a damped spring) into a quick-settings panel. Pills below it show what is happening: notifications, music, coding-agent sessions, charging, and more. Everything runs locally.

<p align="center">
  <img src="docs/screenshots/closed-notch.png" alt="Closed notch"><br>
  <img src="docs/screenshots/notification-stack.png" width="380" alt="Notification pills">
  <img src="docs/screenshots/quick-settings-light.png" width="380" alt="Light theme">
</p>

## Features

- **Notch** flush with the top of the screen: clock, microphone/camera in-use dots, Bluetooth, Wi-Fi, mute, Focus, battery.
- **Quick settings**: Bluetooth (connect/disconnect, pair), Wi-Fi (join known networks, enter a password for new ones), microphone mute, Focus (Windows Do Not Disturb), volume, brightness (built-in laptop panel), and a transparency slider.
- **Pills below the notch**
  - Windows toast notifications with the real app icon
  - Telegram unread messages, read through UI Automation (Telegram needs "Use Windows notifications" on)
  - Claude Code and Codex sessions: running tool, permission request, finished message
  - Music (media controls), screen recording timer, volume, keyboard layout, Caps Lock, device connected, battery and charging animation
  - Internet / VPN state
- **Pinned apps**: up to 6 icons in the notch, up to 14 in the panel. Drop an exe or shortcut on the island to pin it.
- **Notch size** 70-160 %, **edge-strip mode**, **transparency** (20-95 %), light/dark following Windows.
- **Real Acrylic blur** behind every pill (DWM).
- Right-to-left text in notifications (Persian, Arabic) is detected and the card is mirrored.
- Starts at logon through a scheduled task.
- Local HTTP endpoint so other programs can post notifications.

## How it works

```mermaid
flowchart LR
  subgraph S[sources.py - one thread per source]
    A[Windows toasts]
    B[Telegram via UI Automation]
    C[Bluetooth, Wi-Fi, audio, battery]
    D[Claude Code and Codex transcripts]
    E[HTTP server 127.0.0.1:47890]
  end
  S -->|Qt signal| I[Island window]
  I --> P[Pill widgets]
  P --> W[DWM Acrylic backdrop window per pill]
```

- `sources.py` runs the event sources on background threads (WinRT notification listener, media sessions, radios, UI Automation for Telegram, psutil for battery/network). Each one calls an `emit(kind, data)` that crosses into the Qt thread as a signal.
- `island.py` contains the `Island` window, the notch and the pill widgets. A pill is added, updated or removed per event.
- Windows can only blur whole windows, so each pill gets a small transparent native window just under it carrying the DWM Acrylic accent. Windows 10 has no DWM rounded corners, so there is no blur there.
- **Local HTTP API** on `127.0.0.1` (default port 47890, config key `port`). The port also acts as the single-instance lock.

  ```bash
  curl -X POST http://127.0.0.1:47890/notify -d '{"app":"Build","title":"CI passed","body":"main is green"}'
  ```
  Other endpoints: `/show` (open the panel) and `/claude` (hook payloads).
- **Claude Code / Codex**: the app tails the session transcripts (`~/.claude/projects/*/*.jsonl`, `~/.codex/sessions/Y/M/D/rollout-*.jsonl`), so it works without hooks. Optionally `python install_hooks.py` adds async hooks (`node hook.js`, needs Node.js) to `~/.claude/settings.json` (a backup is written first; `--remove` undoes it) so the final message is picked up directly.

## Installation

1. Download `Dynamic-Setup-2.6.0.exe` from [Releases](../../releases) and run it. No administrator rights needed; it installs per user to `%LOCALAPPDATA%\Programs\dynamic`.
2. Or download the portable zip, extract anywhere and run `dynamic.exe`.

The executable is not code-signed, so Windows SmartScreen may warn: choose **More info, then Run anyway**.

Requires Windows 10 1809+ or Windows 11, 64-bit. Notification access must be allowed for toast pills (Settings, Privacy, Notifications).

## Usage

- **Click the notch** to open quick settings; Esc, moving the mouse away or clicking elsewhere closes it.
- **Tray menu**: open quick settings, play demo, start with Windows, transparent, edge mode, appearance (auto/light/dark), file type icons, edit config, open log, quit.
- **Right-click the notch** to fold it into an edge strip; click the strip to bring it back.
- **Pins**: `+` in the panel, or drop a file on the island; right-click a pin for Unpin / Open file location.
- **Size**: `-` / `+` in the panel footer.
- **Focus**: the Focus tile holds notifications back until a timer ends or you turn it off.
- Starting the app a second time opens the quick settings of the running one.

## Run from source

```powershell
py -3.11 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python island.py
```

Tests: `.venv\Scripts\python test_ui.py` (UI checks with fake back-ends, screenshots go to `shots/`), `python sources.py`, `python island.py --selftest`. Build the exe and installer with `powershell -File build.ps1` (needs `pip install pyinstaller` and Inno Setup 6; it also installs the build into `%LOCALAPPDATA%\Programs\dynamic`).

## Configuration

`%APPDATA%\dynamic\config.json` (log: `%APPDATA%\dynamic\dynamic.log`). Main keys:

| Key | Meaning |
|---|---|
| `port` | local HTTP port (47890) |
| `theme` | `auto`, `light`, `dark` |
| `notify_seconds`, `notify_max`, `notify_ignore` | toast lifetime, max visible, apps to ignore |
| `scale` | notch size 0.7-1.6 |
| `pins` | pinned apps |
| `transparent`, `opacity` | see-through backgrounds, % kept (20-95) |
| `edge` | edge-strip mode |
| `focus` | Focus state |
| `autostart` | start at logon |
| `recorders`, `rec_cpu_percent`, `rec_title_words` | screen-recorder detection |
| `low_battery` | low battery threshold (%) |
| `net_global`, `net_filtered`, `net_domestic` | URLs for the internet/VPN indicator |

## Privacy

There is no telemetry, no account and no cloud service. Notifications, Telegram rows and session transcripts are read locally and shown, never stored or uploaded. The HTTP server binds to `127.0.0.1` only. The one network activity is the internet/VPN indicator, which periodically requests the URLs in `net_global`, `net_filtered` and `net_domestic` (by default Microsoft, Cloudflare, Google, YouTube, Telegram and a few Iranian sites) to tell online, offline and VPN apart. Edit those lists in the config to change them.

## Troubleshooting

- **Nothing appears / second launch does nothing**: it is already running (check the tray); the port must be free.
- **No toast pills**: allow notification access and check the log.
- **No Telegram pills**: enable "Use Windows notifications" in Telegram.
- **No blur**: Windows 10 has no DWM rounded corners, so blur is disabled there.
- **Brightness slider missing**: only the built-in laptop panel is supported.
- **Running from source with the Microsoft Store Python** redirects `%APPDATA%` into its package folder; the exe does not.

## License and credits

MIT, see [LICENSE](LICENSE). Bundles the [Vazirmatn](https://github.com/rastikerdar/vazirmatn) font (SIL Open Font License) for Persian text. The optional file type icon pack used by the Windows installer is not included in this repository (its source license is not documented).
