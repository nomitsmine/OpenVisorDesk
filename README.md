<p align="center"><img src="icon.png" width="96" alt=""></p>

# OpenVisorDesk

Virtual monitors on Windows that stay put when you turn your head, for the original XREAL Air. Free and open source.

![The control window](docs/screenshot.png)

- Up to six virtual screens, in one or more rows, each with its own size
- Portrait, ultrawide and curved screens
- Head tracking straight from the glasses, with no phone or extra hardware
- Look to zoom: the screen you face grows, so its text is easier to read
- Saved setups, such as one for work and one for movies
- Shortcuts, which you can change, to recenter or send a window to another screen
- Automatic correction of slow sideways drift
- Can start by itself when the glasses are plugged in
- Puts your normal screen layout back when it stops
- No accounts, analytics or network code

## Get started

1. Install the [Parsec Virtual Display Driver](https://github.com/nomi-san/parsec-vdd/releases) 0.45.
2. Download the zip from [Releases](https://github.com/nomitsmine/OpenVisorDesk/releases) and extract the whole folder.
3. Plug in the glasses, press **Windows+P** and choose **Extend**.
4. Open **OpenVisorDesk.exe** and press **Start**.

The [user guide](docs/GUIDE.md) covers shortcuts, settings and problems.

The .exe is not code-signed, so Windows may warn about it, and Smart App Control blocks it completely. Please don't turn Smart App Control off for this; run from source instead.

## What works

| | Status |
| --- | --- |
| Original XREAL Air / Nreal Air | Works, tested on one pair |
| XREAL Air 2, Air 2 Pro | Recognized, but untested |
| Air 2 Ultra, One and other brands | Not supported yet |
| Windows 11 | Tested on one AMD laptop |
| Windows 10, Intel or NVIDIA graphics | Untested |
| Four to six screens | Tested without glasses only |

Head rotation only: leaning does not move the screens. Protected video may appear black.

## Run from source

Install [Python](https://www.python.org/downloads/) 3.10 or newer, download this repository and double-click `OpenVisorDesk.bat`. There are no packages to install.

```
"OpenVisorDesk.bat" --check      report what is connected; changes nothing
"OpenVisorDesk.bat" --preview    try it without glasses
python test_openvisordesk.py     run the tests; no glasses needed
python build.py               make the .exe and zip in dist/
```

## How it works

| File | Job |
| --- | --- |
| `ui.py` | The control window |
| `main.py` | The part that runs while the screens are on |
| `tracking.py` | Reads the motion sensor and works out where you are looking |
| `displays.py` | Adds and removes virtual monitors, arranges and restores the desktop |
| `render.py` | Copies each virtual monitor and draws it in 3D with Direct3D 11 |
| `shortcuts.py`, `tray.py` | Keyboard shortcuts, and the icon beside the clock |
| `build.py`, `launcher.cs` | Make the download |

The control window and the drawing run as separate processes. If the window closes or crashes, the other part notices, stops and restores your screens. If everything crashes, the driver removes the virtual screens by itself.

## Support the project

It is free, and every feature stays free. If it helps you and you would like to say thanks, use the **Sponsor** button on this page once it is available. Bug reports help just as much.

## Credits

The glasses' protocol was worked out by [ar-drivers-rs](https://github.com/badicsalex/ar-drivers-rs) and [nrealAirLinuxDriver](https://gitlab.com/TheJackiMonster/nrealAirLinuxDriver), and the display driver's by [parsec-vdd](https://github.com/nomi-san/parsec-vdd). See [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

Released under the [MIT licence](LICENSE). This is an unofficial project, not made by, approved by or connected with XREAL or Parsec.
