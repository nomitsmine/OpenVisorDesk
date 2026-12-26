# User guide

## Before you start

You need:

- Windows 11 or 10 (64-bit). Only Windows 11 has been tested.
- An original XREAL Air (sold earlier as Nreal Air). The Air 2 and Air 2 Pro are recognized but untested. Other models are not supported yet.
- A USB-C port that can output video.
- The free [Parsec Virtual Display Driver](https://github.com/nomi-san/parsec-vdd/releases), version 0.45. The app's **Get the display driver** button opens the same page.

Close Nebula or any other program that talks to the glasses.

## Install

Choose one download from [Releases](https://github.com/nomitsmine/OpenVisorDesk/releases):

- **The .exe:** open it. The first time, it unpacks the app to `%LOCALAPPDATA%\OpenVisorDesk`, and then it starts. To update, open a newer .exe; your settings are kept. To remove the app, delete that folder and the .exe.
- **The .zip:** extract the whole folder, for example to `Documents`, then open **OpenVisorDesk.exe** inside it. Do not run it from inside the zip. To remove the app, delete the folder.

### If Windows blocks it

The app is not code-signed, because certificates cost money. Windows may therefore warn you.

- **"Windows protected your PC" (SmartScreen):** check that you downloaded it from the official project page, then choose **More info** and **Run anyway**.
- **Smart App Control:** this has no "run anyway" button. You do not need to turn it off. Try running from source instead, as described in the [README](https://github.com/nomitsmine/OpenVisorDesk#run-from-source).

## First use

1. Plug in the glasses, press **Windows+P** and choose **Extend**.
2. Open the app. All three lights under **Ready check** should be green.
3. Lay the glasses flat and still for about 3 seconds so the sensor can settle.
4. Press **Start**, put the glasses on and look straight ahead. Each screen takes about 3 seconds to appear, and your display may flicker.
5. The new screens sit above your computer's own screen, so move the mouse up to reach them.
6. Press **Stop** when you are done. Your normal screen layout comes back.

No glasses nearby? **Try it without glasses** opens a small window with simulated head movement.

## Shortcuts

These work from any program while the screens are running. Change them in the **Shortcuts** tab while the screens are stopped.

| Keys | Action |
| --- | --- |
| Ctrl+Alt+Home | Recenter where you are looking |
| Ctrl+Alt+PageUp | Bring the screens closer |
| Ctrl+Alt+PageDown | Push the screens away |
| Ctrl+Alt+F | Screens follow your head, on or off |
| Ctrl+Alt+Q | Stop and put your screens back |
| Ctrl+Alt+1 to 6 | Send the window you are using to that screen; the mouse goes with it |
| Ctrl+Alt+0 | Send it back to your main screen |

A shortcut needs at least two of Ctrl, Alt, Shift and Win, so it cannot get in the way of typing. The app tells you if another program already uses it. Windows of programs that run as administrator cannot be moved.

## Setups

A setup remembers the screens and the view: number, sizes, rows, distance, gap, curve and zoom. Pick one from the list, or arrange things your way and choose **Save as**. Four are included to start from.

You can switch setups while running. If the screens themselves differ, the app restarts them, which takes a few seconds for each screen.

## Settings

Settings are saved automatically.

**Screens** (used the next time you press Start)

| Setting | What it does |
| --- | --- |
| The picture | Click a screen to give it its own size, including portrait and ultrawide |
| Number of screens | 1 to 6. If your PC allows fewer, the app carries on with as many as it can and tells you |
| Screens per row | 6 screens with 3 per row makes two rows |
| Size of all screens | Sets every screen to the same size |

**View** (takes effect straight away)

| Setting | What it does |
| --- | --- |
| Distance | At 1.0 the middle screen is as tall as your view. Higher shows more at once, with smaller text |
| Look to zoom | Enlarges the screen you look at, up to filling your view. It needs Distance above 1 |
| Curve | Bends the screens around you. Most useful for an ultrawide |
| Gap between screens | Empty space between screens, in degrees |
| Motion prediction | Raise it if screens trail your head; lower it if they jitter |
| Lens angle | Leave on automatic unless screens slide as you turn |

**Options**

| Setting | What it does |
| --- | --- |
| Correct slow sideways drift | While your head rests near the middle of a screen for 3 seconds, that screen is slowly eased back to the center. Turn it off if you prefer to recenter yourself |
| Start when the glasses are plugged in | The app must be open, or waiting beside the clock. Closing the window then hides it; right-click its icon to quit |

If the glasses are unplugged while the screens are running, the app stops and puts your screens back after a few seconds.

The refresh rate can be changed with `refresh` in `app\config.json`, which appears after you change a setting or press Start.

## Problems

| Problem | Try this |
| --- | --- |
| Only black in the glasses | Press Ctrl+Alt+Home. You are probably looking away from the screens. |
| Glasses screen light is red | Press Windows+P and choose Extend. Try another USB-C port; not all of them carry video. |
| Head tracking light is red | Unplug the glasses and plug them in again. |
| "could not open the glasses" | Close other XREAL software. |
| Screens slowly drift sideways | Check that drift correction is on in **Options**. If it is still strong, lay the glasses still for a few seconds, then press Ctrl+Alt+Home. |
| Look to zoom does nothing | Raise Distance above 1. |
| A window is stuck on a screen that is gone | Click it on the taskbar, then press Windows+Shift+arrow to move it. |
| Screens remain after a crash | Wait. The driver removes them itself, about 3 seconds per screen. |
| Fewer screens than you chose | The display driver refused to add more. Press Stop, wait 10 seconds and press Start again. |
| Low frame rate | Use fewer or smaller screens. |

**Show messages** displays details that are useful in a bug report.

## Limits

- It follows head rotation only. Leaning does not move the screens.
- Protected video, such as Netflix, may appear black.
- Your computer's own screen stays on.

## Privacy

The app has no network code, accounts or analytics. It draws your screens straight to the glasses and does not save pictures of them. Buttons that open a web page use your normal browser.
