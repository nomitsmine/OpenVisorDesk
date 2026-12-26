# OpenVisorDesk

Up to six virtual monitors around you in XREAL Air glasses. They stay still when you turn your head. Free and open source, for Windows.

![Drawing: three virtual screens in a room, with a frame showing the part you see through the glasses](docs/hero.png)

**[Download](https://github.com/nomitsmine/OpenVisorDesk/releases)** · **[User guide](docs/GUIDE.md)** · **[Report a problem](https://github.com/nomitsmine/OpenVisorDesk/issues)**

## What you get

- **Real Windows monitors.** Drag windows onto them, snap, go full screen. Your programs need no special support.
- **Your own arrangement.** One to six screens in rows, each with its own size: landscape, portrait, ultrawide, flat or curved.
- **Look to zoom.** The screen you're facing can grow until its text is easy to read.
- **Saved setups.** Keep one for work and one for movies, and switch while it's running.
- **Keyboard control.** Recenter, or send a window to another screen. You can change the keys.
- **Starts by itself,** if you like, when you plug in the glasses.
- **Private.** No accounts, analytics or network code. Your normal screen layout comes back when it stops.

## Get started

1. Install version 0.45 of the free [Parsec Virtual Display Driver](https://github.com/nomi-san/parsec-vdd/releases).
2. Download the `.exe` from [Releases](https://github.com/nomitsmine/OpenVisorDesk/releases) and open it. Prefer a folder you can move around? Take the `.zip`.
3. Plug in the glasses, press **Windows+P** and choose **Extend**.
4. Look straight ahead and press **Start**.

No glasses yet? Choose **Try it without glasses**.

> [!NOTE]
> The app isn't code-signed yet, so Windows may warn you, and Smart App Control may block it. Please don't turn Smart App Control off for this. [Run it from source](#run-from-source) instead.

![The app's window, with a ready check, a Start button and the screen arrangement](docs/screenshot.png)

## What works today

| | |
| --- | --- |
| XREAL Air (Nreal Air) | Works, tested on one pair |
| XREAL Air 2, Air 2 Pro | Recognized, untested. [Tell us how it goes](https://github.com/nomitsmine/OpenVisorDesk/issues) |
| Air 2 Ultra, One and other brands | Not yet |
| Windows 11 with AMD graphics | Works, tested on one laptop |
| Windows 10, Intel or NVIDIA graphics | Untested |

This is a young project. The newest features, such as look to zoom, drift correction, curved screens and automatic start, have only been tested with simulated head movement so far.

It follows your head as it turns, but not when you lean. Protected video, such as Netflix, may show as black.

## Run from source

Install [Python](https://www.python.org/downloads/) 3.10 or newer, download this repository and double-click `OpenVisorDesk.bat`. There are no packages to install.

| Command | What it does |
| --- | --- |
| `OpenVisorDesk.bat --check` | Reports what is connected and changes nothing |
| `OpenVisorDesk.bat --preview` | Runs without glasses |
| `python test_openvisordesk.py` | Runs the tests, no glasses needed |
| `python build.py` | Builds the `.exe` and `.zip` in `dist` |

<details>
<summary>How the code is organized</summary>

| File | Job |
| --- | --- |
| `ui.py` | The control window |
| `main.py` | The part that runs while the screens are on |
| `tracking.py` | Reads the motion sensor and works out where you are looking |
| `displays.py` | Adds and removes virtual monitors, arranges and restores the desktop |
| `render.py` | Copies each virtual monitor and draws it in 3D with Direct3D 11 |
| `shortcuts.py`, `tray.py` | Keyboard shortcuts, and the icon beside the clock |
| `build.py`, `launcher.cs` | Make the downloads |
| `docs/` | The user guide and the website |

The control window and the drawing run as separate processes. If the window closes or crashes, the other part notices, stops and restores your screens. If everything crashes, the driver removes the virtual screens by itself.

</details>

## Help out

Trying it on other glasses or graphics cards helps most. See [CONTRIBUTING.md](CONTRIBUTING.md) for code changes.

## Credits

The glasses' protocol was worked out by [ar-drivers-rs](https://github.com/badicsalex/ar-drivers-rs) and [nrealAirLinuxDriver](https://gitlab.com/TheJackiMonster/nrealAirLinuxDriver), and the display driver's by [parsec-vdd](https://github.com/nomi-san/parsec-vdd). See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

[MIT License](LICENSE). This is an unofficial project, not made by, approved by or connected with XREAL or Parsec.
