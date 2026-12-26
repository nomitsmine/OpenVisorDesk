"""OpenVisorDesk: head-tracked virtual monitors for the original XREAL Air.

  python main.py              use the glasses
  python main.py --check      report what is connected; changes nothing
  python main.py --preview    small window with simulated head movement
Options: --screens N, --distance D, --seconds N (stop by itself), --shot FILE.png (test picture)
"""
import argparse
import copy
import ctypes as C
import json
import math
import os
import sys
import threading
import time
from ctypes import wintypes as W

import displays
import shortcuts
import tracking
from tracking import k32, q_conj, q_from_rotvec, q_mul, yaw_pitch

user32 = C.WinDLL("user32", use_last_error=True)
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "config.json")

DEFAULTS = {
    "screens": 3,               # 1 to 6
    "columns": 3,               # screens per row
    "width": 1920, "height": 1080, "refresh": 60,
    "sizes": [],                # own size per screen, e.g. [[1080, 1920], null, [1080, 1920]]
    "distance": 1.0,            # 1.0 = one screen fills the view; larger = further away
    "gap_degrees": 1.5,
    "curve": 0,                 # 0 = flat, 1 = wrapped evenly around you
    "focus_zoom": 1.0,          # how much the screen you look at grows; 1.0 = off
    "drift_correction": 1,      # 1 = on, 0 = off
    "vertical_fov": 0,          # 0 = automatic
    "prediction_ms": 20,        # raise if screens lag behind, lower if they jitter
    "auto_start": 0,            # used by the control window: start when the glasses appear
    "shortcuts": {"recenter": "Ctrl+Alt+Home", "closer": "Ctrl+Alt+PageUp", "further": "Ctrl+Alt+PageDown",
                  "follow": "Ctrl+Alt+F", "quit": "Ctrl+Alt+Q"},
    "move_keys": "Ctrl+Alt",    # with 1 to 6: send a window to that screen; 0: back. "" = off
}

LIMITS = {"screens": (1, 6), "columns": (1, 6), "width": (640, 3840), "height": (480, 2160),
          "refresh": (24, 240), "distance": (0.5, 4), "gap_degrees": (0, 30), "curve": (0, 1),
          "focus_zoom": (1, 2.5), "drift_correction": (0, 1), "vertical_fov": (0, 60),
          "prediction_ms": (0, 60), "auto_start": (0, 1)}
WHOLE = ("screens", "columns", "width", "height", "refresh", "drift_correction", "auto_start")
LIVE = ("distance", "gap_degrees", "curve", "focus_zoom", "drift_correction", "vertical_fov",
        "prediction_ms")        # can change while running
ACTIONS = tuple(DEFAULTS["shortcuts"])
MOVE_KEYS = ("Ctrl+Alt", "Ctrl+Shift", "Alt+Shift", "Ctrl+Alt+Shift", "")

WNDPROC = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASSW(C.Structure):
    _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("a", C.c_int), ("b", C.c_int),
                ("instance", W.HANDLE), ("icon", W.HANDLE), ("cursor", W.HANDLE),
                ("brush", W.HANDLE), ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]


user32.DefWindowProcW.restype = C.c_ssize_t
user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.CreateWindowExW.restype = W.HWND
user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int,
                                   C.c_int, W.HWND, W.HANDLE, W.HANDLE, C.c_void_p]
user32.DestroyWindow.argtypes = [W.HWND]
user32.GetForegroundWindow.restype = W.HWND
user32.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
user32.IsZoomed.argtypes = [W.HWND]
user32.ShowWindow.argtypes = [W.HWND, C.c_int]
user32.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
user32.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]
user32.RegisterHotKey.argtypes = [W.HWND, C.c_int, W.UINT, W.UINT]
user32.PeekMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]
user32.SetProcessDpiAwarenessContext.argtypes = [C.c_void_p]
k32.GetModuleHandleW.restype = W.HANDLE
k32.GetModuleHandleW.argtypes = [W.LPCWSTR]
k32.CreateMutexW.restype = W.HANDLE
k32.CreateMutexW.argtypes = [C.c_void_p, W.BOOL, W.LPCWSTR]


def clean_size(size):
    """A usable [width, height], or None to use the common size. Tall means portrait."""
    if not (isinstance(size, (list, tuple)) and len(size) == 2 and all(type(n) is int for n in size)):
        return None
    long, short = max(size), min(size)
    long, short = max(640, min(3840, long)), max(480, min(2160, short))
    return [short, long] if size[1] > size[0] else [long, short]


def load_config():
    config = copy.deepcopy(DEFAULTS)
    if os.path.exists(CONFIG):
        try:
            with open(CONFIG, encoding="utf-8") as f:
                saved = json.load(f)
        except ValueError as error:
            raise SystemExit(f"config.json has a typing mistake: {error}")
        for key in LIMITS:
            if key in saved:
                if isinstance(saved[key], bool) or not isinstance(saved[key], (int, float)):
                    raise SystemExit(f"config.json: {key} must be a number")
                config[key] = saved[key]
        if isinstance(saved.get("sizes"), list):
            config["sizes"] = [clean_size(size) for size in saved["sizes"][:6]]
        if isinstance(saved.get("shortcuts"), dict):
            for name in ACTIONS:
                try:
                    shortcuts.parse(saved["shortcuts"][name])
                    config["shortcuts"][name] = saved["shortcuts"][name]
                except (KeyError, ValueError, AttributeError):
                    pass        # keep the default for this one
        if saved.get("move_keys") in MOVE_KEYS:
            config["move_keys"] = saved["move_keys"]
    for key, (low, high) in LIMITS.items():
        config[key] = max(low, min(high, config[key]))
    for key in WHOLE:
        config[key] = int(config[key])
    return config


def screen_sizes(config):
    """The (width, height) of every screen."""
    own = config["sizes"] + [None] * 6
    return [tuple(own[i] or (config["width"], config["height"])) for i in range(config["screens"])]


def save_config(config):
    """Write a complete new file first, so a crash cannot leave half a file."""
    temporary = CONFIG + ".new"
    with open(temporary, "w", encoding="utf-8") as f:
        json.dump({key: config[key] for key in DEFAULTS}, f, indent=2)
        f.write("\n")
    os.replace(temporary, CONFIG)


def hotkeys(config):
    """(modifiers, key, action) for everything to register."""
    found = [(*shortcuts.parse(text), action) for action, text in config["shortcuts"].items()]
    if config["move_keys"]:
        for number in range(config["screens"] + 1):
            found.append((*shortcuts.parse(f"{config['move_keys']}+{number}"), f"move {number}"))
    return found


class Control:
    """Commands from the control window, one per line on standard input.

    recenter, closer, further, follow, quit, or: set KEY NUMBER
    End of input means the control window is gone, so quit and tidy up.
    """

    def __init__(self, stream):
        self.quitting = False
        self._pending, self._lock = [], threading.Lock()
        threading.Thread(target=self._read, args=(stream,), daemon=True, name="control").start()

    def _read(self, stream):
        for line in stream:
            self.feed(line)
        self.feed("quit")

    def feed(self, line):
        words = line.split()
        if len(words) == 1 and words[0] in ACTIONS:
            item = (words[0], None)
            self.quitting = self.quitting or words[0] == "quit"
        elif len(words) == 3 and words[0] == "set" and words[1] in LIVE:
            try:
                low, high = LIMITS[words[1]]
                item = (words[1], max(low, min(high, float(words[2]))))
            except ValueError:
                return
        else:
            return
        with self._lock:
            self._pending.append(item)

    def take(self):
        with self._lock:
            items, self._pending = self._pending, []
        return items


class Window:
    def __init__(self, x, y, w, h, preview, keys):
        self.closed = False
        self._proc = WNDPROC(self._message)     # keep a reference: Windows calls it
        instance = k32.GetModuleHandleW(None)
        cls = WNDCLASSW(proc=self._proc, instance=instance, name="OpenVisorDesk")
        user32.RegisterClassW(C.byref(cls))
        if preview:
            rect = W.RECT(0, 0, w, h)
            user32.AdjustWindowRectEx(C.byref(rect), 0x00CA0000, False, 0)
            w, h = rect.right - rect.left, rect.bottom - rect.top
        style, extra = (0x10CA0000, 0) if preview else (0x90000000, 0x08000088)
        self.hwnd = user32.CreateWindowExW(extra, "OpenVisorDesk", "OpenVisorDesk", style,
                                           x, y, w, h, None, None, instance, None)
        if not self.hwnd:
            raise C.WinError(C.get_last_error())
        self.keys = dict(enumerate(keys, 1))
        self.missing = [shortcuts.text_of(modifiers, code) for key, (modifiers, code, _) in self.keys.items()
                        if not user32.RegisterHotKey(self.hwnd, key, modifiers, code)]

    def _message(self, hwnd, message, wparam, lparam):
        if message == 0x0010:       # WM_CLOSE
            self.closed = True
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def actions(self):
        found, msg = [], W.MSG()
        while user32.PeekMessageW(C.byref(msg), None, 0, 0, 1):
            if msg.message == 0x0312 and msg.wParam in self.keys:
                found.append(self.keys[msg.wParam][2])
            user32.TranslateMessage(C.byref(msg))
            user32.DispatchMessageW(C.byref(msg))
        return found + (["quit"] if self.closed else [])

    def close(self):
        user32.DestroyWindow(self.hwnd)


class View:
    """Turns the raw head pose into the pose used for drawing."""

    def __init__(self, distance):
        self.distance = distance
        self.follow = False
        self.yaw = self.pitch = 0.0

    def recenter(self, head):
        self.yaw, self.pitch = yaw_pitch(head)

    def relative(self, head):
        if self.follow:
            return (1.0, 0.0, 0.0, 0.0)
        level = q_mul(q_from_rotvec(0, self.yaw, 0), q_from_rotvec(self.pitch, 0, 0))
        return q_mul(q_conj(level), head)

    def act(self, action, head):
        if action == "recenter":
            self.recenter(head)
        elif action == "closer":
            self.distance = max(0.5, self.distance / 1.1)
        elif action == "further":
            self.distance = min(4.0, self.distance * 1.1)
        elif action == "follow":
            self.follow = not self.follow
            self.recenter(head)


class DriftGuard:
    """Cancels slow sideways drift.

    The glasses cannot sense which way is north, so the picture creeps sideways. While
    the head rests on a screen, near its middle, that screen is eased back to centre,
    too slowly to notice.
    """
    REST, WAIT = math.radians(1.5), 3.0
    REACH, FASTEST = math.radians(6), math.radians(0.2)     # per second

    def __init__(self):
        self.anchor, self.still = None, 0.0

    def update(self, view, head, offset, half_width, dt):
        """offset: how far right of the gaze the looked-at screen's centre is, or None."""
        facing = yaw_pitch(head)
        if self.anchor is None or max(abs(math.remainder(a - b, math.tau))
                                      for a, b in zip(facing, self.anchor)) > self.REST:
            self.anchor, self.still = facing, 0.0
            return
        self.still += dt
        if self.still < self.WAIT or offset is None or view.follow:
            return
        if abs(offset) < min(self.REACH, 0.6 * half_width):
            view.yaw += max(-self.FASTEST, min(self.FASTEST, offset * 0.1)) * dt


class Focus:
    """Finds the screen being looked at and brings it smoothly closer."""
    DWELL, EASE = 0.35, 0.12        # seconds

    def __init__(self, count):
        self.zoom = [1.0] * count
        self.screen = self._next = None
        self._since = 0.0

    def update(self, looked_at, amount, dt):
        if looked_at != self._next:
            self._next, self._since = looked_at, 0.0
        self._since += dt
        if self._since >= self.DWELL:
            self.screen = looked_at
        step = 1 - math.exp(-dt / self.EASE)
        for i, now in enumerate(self.zoom):
            self.zoom[i] = now + ((amount if i == self.screen else 1.0) - now) * step


def looked_at(centres, panels, distance):
    """The number of the screen in front of the wearer's nose, or None."""
    best, screen = 0.0, None
    for i, ((x, y, depth), panel) in enumerate(zip(centres, panels)):
        if depth <= 0:
            continue
        outside = max(abs(x) - math.atan(panel.w / 2 / distance), abs(y) - math.atan(panel.h / 2 / distance))
        if outside < best:
            best, screen = outside, i
    return screen


def move_window(target, screens, own):
    """Send the window in use to another screen, keeping its place on the screen."""
    hwnd = user32.GetForegroundWindow()
    kind = C.create_unicode_buffer(64)
    user32.GetClassNameW(hwnd, kind, 64)
    if not hwnd or hwnd == own or kind.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        return
    big, rect = bool(user32.IsZoomed(hwnd)), W.RECT()
    if big:
        user32.ShowWindow(hwnd, 9)      # it must be normal size while it moves
    user32.GetWindowRect(hwnd, C.byref(rect))
    w, h = min(rect.right - rect.left, target.w), min(rect.bottom - rect.top, target.h)
    middle = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
    source = next((d for d in screens if d.contains(*middle)), target)
    place = lambda at, start, room, length, start2, room2: \
        start2 + int(max(0, min(1, (at - start) / max(1, room - length))) * (room2 - length))
    x = place(rect.left, source.x, source.w, w, target.x, target.w)
    y = place(rect.top, source.y, source.h, h, target.y, target.h)
    if not user32.SetWindowPos(hwnd, None, x, y, w, h, 0x0014):
        print("That window belongs to a program with administrator rights, so it cannot be moved.")
    else:
        user32.SetCursorPos(x + w // 2, y + h // 2)
    if big:
        user32.ShowWindow(hwnd, 3)


def check(seconds=4):
    print("Screens:")
    for display in displays.list_displays():
        print("  ", display)
    if not any(d.glasses for d in displays.list_displays()):
        print("   -> the glasses are not showing as a screen")
    try:
        vdd = displays.VirtualDisplays()
        print(f"Virtual display driver: ready (0.{vdd.version()})")
        vdd.close()
    except OSError as error:
        print("Virtual display driver:", error)
    tracker = tracking.GlassesTracker()
    tracker.start()
    end = time.monotonic() + seconds
    while time.monotonic() < end and not tracker.connected:
        time.sleep(0.1)
    print("Head tracking:", tracker.status)
    if tracker.connected:
        print("  Turn left, look up, tilt your head; the numbers should follow (Ctrl+C to stop).")
        print("  Turning left should raise yaw, and looking up should raise pitch.")
        try:
            for _ in range(60):
                yaw, pitch = yaw_pitch(tracker.fusion.q)
                accel = math.sqrt(sum(a * a for a in tracker.last_accel))
                print(f"  yaw {math.degrees(yaw):7.1f}  pitch {math.degrees(pitch):6.1f}  "
                      f"gravity {accel:5.2f}", end="\r", flush=True)
                time.sleep(0.25)
        except KeyboardInterrupt:
            pass
        print()
    tracker.stop()


def keep_cursor_visible(glasses, last):
    """The glasses' own desktop is covered, so bounce the mouse off it."""
    point = W.POINT()
    if not user32.GetCursorPos(C.byref(point)):
        return last
    if glasses.contains(point.x, point.y):
        user32.SetCursorPos(*last)
        return last
    return point.x, point.y


def reattach(captures):
    """Windows can rename screens when displays change; find ours again."""
    now = {d.monitor_ids[0]: d.name for d in displays.list_displays() if len(d.monitor_ids) == 1}
    if any(c.monitor_id not in now for c in captures):
        raise OSError("Windows removed the virtual screens")
    for capture in captures:
        capture.name, capture.failures = now[capture.monitor_id], 0


def run(args, config, control=None):
    import render       # loads Direct3D only when it is needed

    original = displays.list_displays()
    if not args.preview and any(d.glasses and d.mirrored for d in original):
        print("The glasses were mirroring another screen; switching to Extend.")
        displays.extend()
        time.sleep(2)
        original = displays.list_displays()
    primary = next(d for d in original if d.primary)
    glasses = next((d for d in original if d.glasses), None)
    if not args.preview:
        if glasses is None:
            raise SystemExit("Windows does not see the glasses as a screen.\n"
                             "Plug them into USB-C, press Windows+P and choose Extend, then try again.")
        if glasses.primary:
            raise SystemExit("The glasses are set as the main display. Make the laptop screen the main one first.")

    tracker = tracking.SimulatedTracker() if args.preview else tracking.GlassesTracker()
    vdd = window = renderer = None
    captures, ours = [], []
    ending = ""
    try:
        tracker.start()
        print("Adding virtual screens (about 4 seconds each; your screen may flicker)...")
        count, columns = config["screens"], min(config["columns"], config["screens"])
        vdd, ours = displays.add_screens(count)
        if len(ours) < count:
            print(f"This PC allows {len(ours)} virtual screens right now, not {count}. Carrying on with {len(ours)}.")
            count = len(ours)
            columns = min(columns, count)
            config = {**config, "screens": count}
        if control:
            print(f"@screens {count}")
        sizes = screen_sizes(config)
        spots = displays.plan_layout(primary, sizes, columns)
        changes = [(d.name, x, y, w, h, config["refresh"], int(h > w))
                   for d, (x, y), (w, h) in zip(ours, spots, sizes)]
        if glasses and not args.preview:
            # Touching only at the corner, so the mouse rarely wanders onto it.
            changes.append((glasses.name, primary.x + primary.w, primary.y + primary.h,
                            glasses.w, glasses.h, glasses.hz, glasses.turned))
        if control and control.quitting:
            raise KeyboardInterrupt
        displays.apply_layout(changes)
        time.sleep(1.0)

        now = {d.name: d for d in displays.list_displays()}
        if args.preview:
            target = now[primary.name]
            box = (target.x + 60, target.y + 60, 1280, 720)
        else:
            target = now[glasses.name]
            box = (target.x, target.y, target.w, target.h)
        window = Window(*box, args.preview, hotkeys(config))
        if window.missing:
            print("These shortcuts are used by another program:", ", ".join(window.missing))
        renderer = render.Renderer(window.hwnd, box[2], box[3], target.name)
        for d in ours:
            captures.append(render.Capture(renderer, d.name))
            captures[-1].monitor_id = d.monitor_ids[0]

        aspect = box[2] / box[3]
        view, guard, focus = View(config["distance"]), DriftGuard(), Focus(count)
        tick = time.perf_counter()
        cursor = (primary.x + primary.w // 2, primary.y + primary.h // 2)
        settled = args.preview
        started = report = time.perf_counter()
        frames, slow, last = 0, 0, started
        if control:
            print("@running")
        print("Running. " + " | ".join(f"{keys} {action}" for action, keys in config["shortcuts"].items()))
        while True:
            renderer.wait()
            for capture in captures:
                capture.update()
            if any(c.failures == 6 for c in captures):      # about 3 seconds without a picture
                reattach(captures)
            head = tracker.pose(config["prediction_ms"] / 1000)
            if not settled and tracker.connected and time.perf_counter() - started > 2:
                view.recenter(head)
                settled = True
            actions = window.actions()
            for name, value in control.take() if control else ():
                if value is None:
                    actions.append(name)
                elif name == "distance":
                    view.distance = value
                else:
                    config[name] = value
            if "quit" in actions:
                break
            for action in actions:
                if action.startswith("move "):
                    number = int(action[5:])
                    screens = displays.list_displays()
                    names = [primary.name] + [c.name for c in captures]
                    goal = next((d for d in screens if d.name == names[number]), None)
                    if goal:        # on its own thread: a frozen program must not freeze the picture
                        threading.Thread(target=move_window, args=(goal, screens, window.hwnd), daemon=True).start()
                else:
                    view.act(action, head)
            if control and actions:
                print(f"@distance {view.distance:.3f}")
                print(f"@follow {int(view.follow)}")
            vfov = config["vertical_fov"] or tracker.vertical_fov or 23.5
            panels = render.panel_layout(sizes, columns, vfov, config["gap_degrees"], config["curve"])
            pose = view.relative(head)
            matrices = [render.panel_matrix(pose, p.yaw, p.pitch, view.distance, vfov, aspect) for p in panels]
            centres = [render.centre_angles(m, vfov, aspect) for m in matrices]
            seen = looked_at(centres, panels, view.distance)
            dt, tick = min(0.1, time.perf_counter() - tick), time.perf_counter()
            # Never larger than the whole view, or its edges would be out of sight.
            focus.update(seen, max(1.0, min(config["focus_zoom"], view.distance)), dt)
            if config["drift_correction"] and settled:
                guard.update(view, head, None if seen is None else centres[seen][0],
                             0 if seen is None else math.atan(panels[seen].w / 2 / view.distance), dt)
            renderer.begin()
            for i in sorted(range(count), key=lambda i: focus.zoom[i]):     # the enlarged one goes on top
                renderer.draw_panel(captures[i], matrices[i], panels[i].w * focus.zoom[i],
                                    panels[i].h * focus.zoom[i], config["curve"] / view.distance)
            now_t = time.perf_counter()
            done = args.seconds and now_t - started >= args.seconds
            if done and args.shot:
                renderer.save_png(args.shot)
            renderer.present()
            frames += 1
            slow += now_t - last > 0.025
            last = now_t
            if done:
                break
            if not args.preview:
                cursor = keep_cursor_visible(target, cursor)
            if now_t - report >= 5:
                print(f"  {frames / (now_t - report):5.1f} frames/s, {slow} late | {tracker.status}")
                frames, slow, report = 0, 0, now_t
        total = time.perf_counter() - report
        if total > 0.5:
            print(f"  {frames / total:5.1f} frames/s, {slow} late | {tracker.status}")
        print("  pictures captured per screen:", [c.frames for c in captures])
    except KeyboardInterrupt:
        pass
    except OSError as error:
        ending = f"Stopped: {error}"
    finally:
        print("Putting your screens back (about 3 seconds each)...")
        for step in [c.close for c in captures] + [renderer and renderer.close, window and window.close,
                                                    tracker.stop, vdd and vdd.close]:
            if step:
                try:
                    step()
                except OSError as error:
                    print("  cleanup:", error)
        try:
            displays.restore(original)
        except OSError as error:
            print("  cleanup:", error)
    if ending:
        raise SystemExit(ending)
    print("Done.")


def main():
    parser = argparse.ArgumentParser(description="Head-tracked virtual monitors for the XREAL Air")
    parser.add_argument("--check", action="store_true", help="report what is connected; changes nothing")
    parser.add_argument("--preview", action="store_true", help="window with simulated head movement")
    parser.add_argument("--screens", type=int, choices=range(1, 7))
    parser.add_argument("--distance", type=float, help="1 = one screen fills the view, 2.5 = see several")
    parser.add_argument("--seconds", type=float, default=0, help="stop after this long")
    parser.add_argument("--control", action="store_true", help=argparse.SUPPRESS)   # used by ui.py
    parser.add_argument("--shot", help="with --seconds: save the last picture as a PNG")
    args = parser.parse_args()
    user32.SetProcessDpiAwarenessContext(C.c_void_p(-4))    # real pixels on every screen
    sys.setswitchinterval(0.0005)       # let drawing and head tracking share time finely
    k32.CreateMutexW(None, False, "Local\\OpenVisorDesk")
    if C.get_last_error() == 183:
        raise SystemExit("OpenVisorDesk is already running. Press Ctrl+Alt+Q to stop it first.")
    if args.check:
        check()
        return
    config = load_config()
    if args.screens:
        config["screens"] = args.screens
    if args.distance:
        config["distance"] = max(0.5, min(4.0, args.distance))
    run(args, config, Control(sys.stdin) if args.control else None)


if __name__ == "__main__":
    main()
