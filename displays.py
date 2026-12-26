"""Virtual monitors (through the installed Parsec display driver) and layout.

The driver removes its monitors by itself about a second after the keep-alive
stops, so even a crash or a killed process cannot leave ghost screens behind.
Interface facts come from nomi-san/parsec-vdd (MIT licensed).
"""
import ctypes as C
import threading
import time
from ctypes import wintypes as W

from tracking import GUID, OVERLAPPED, device_paths, k32, open_overlapped

user32 = C.WinDLL("user32", use_last_error=True)

VDD_GUID = GUID.parse("00b41627-04c4-429e-a26e-0265cf50c8fa")
VDD_ADD, VDD_REMOVE, VDD_UPDATE, VDD_VERSION = 0x22E004, 0x22A008, 0x22A00C, 0x22E010
# EDID maker codes used by XREAL/Nreal glasses.
GLASSES_CODES = ("MRG", "NRE", "XRE", "XRL")


class DISPLAY_DEVICEW(C.Structure):
    _fields_ = [("cb", W.DWORD), ("DeviceName", W.WCHAR * 32), ("DeviceString", W.WCHAR * 128),
                ("StateFlags", W.DWORD), ("DeviceID", W.WCHAR * 128), ("DeviceKey", W.WCHAR * 128)]


class DEVMODEW(C.Structure):
    _fields_ = [("dmDeviceName", W.WCHAR * 32), ("dmSpecVersion", W.WORD), ("dmDriverVersion", W.WORD),
                ("dmSize", W.WORD), ("dmDriverExtra", W.WORD), ("dmFields", W.DWORD),
                ("x", W.LONG), ("y", W.LONG), ("dmDisplayOrientation", W.DWORD),
                ("dmDisplayFixedOutput", W.DWORD), ("dmColor", C.c_short), ("dmDuplex", C.c_short),
                ("dmYResolution", C.c_short), ("dmTTOption", C.c_short), ("dmCollate", C.c_short),
                ("dmFormName", W.WCHAR * 32), ("dmLogPixels", W.WORD), ("dmBitsPerPel", W.DWORD),
                ("width", W.DWORD), ("height", W.DWORD), ("dmDisplayFlags", W.DWORD), ("hz", W.DWORD),
                ("dmICMMethod", W.DWORD), ("dmICMIntent", W.DWORD), ("dmMediaType", W.DWORD),
                ("dmDitherType", W.DWORD), ("dmReserved1", W.DWORD), ("dmReserved2", W.DWORD),
                ("dmPanningWidth", W.DWORD), ("dmPanningHeight", W.DWORD)]


k32.DeviceIoControl.argtypes = [W.HANDLE, W.DWORD, C.c_void_p, W.DWORD, C.c_void_p, W.DWORD,
                                C.c_void_p, C.POINTER(OVERLAPPED)]
k32.GetOverlappedResultEx.argtypes = [W.HANDLE, C.POINTER(OVERLAPPED), C.POINTER(W.DWORD), W.DWORD, W.BOOL]
user32.EnumDisplayDevicesW.argtypes = [W.LPCWSTR, W.DWORD, C.POINTER(DISPLAY_DEVICEW), W.DWORD]
user32.EnumDisplaySettingsExW.argtypes = [W.LPCWSTR, W.DWORD, C.POINTER(DEVMODEW), W.DWORD]
user32.ChangeDisplaySettingsExW.argtypes = [W.LPCWSTR, C.POINTER(DEVMODEW), W.HWND, W.DWORD, C.c_void_p]
user32.SetDisplayConfig.argtypes = [C.c_uint32, C.c_void_p, C.c_uint32, C.c_void_p, C.c_uint32]


def maker(monitor_id):
    """The maker/model code, e.g. MRG3132, from a monitor's device path."""
    parts = monitor_id.upper().split("#")
    return parts[1] if len(parts) > 1 else ""


class Display:
    def __init__(self, name, monitor_ids, primary, mode):
        self.name, self.monitor_ids, self.primary = name, monitor_ids, primary
        self.x, self.y, self.w, self.h, self.hz = mode.x, mode.y, mode.width, mode.height, mode.hz
        self.turned = mode.dmDisplayOrientation     # 0 = landscape, 1 = turned 90 degrees

    @property
    def virtual(self):
        return bool(self.monitor_ids) and all(maker(m).startswith("PSC") for m in self.monitor_ids)

    @property
    def glasses(self):
        return any(maker(m).startswith(GLASSES_CODES) for m in self.monitor_ids)

    @property
    def mirrored(self):
        """Several monitors are showing this same picture (Duplicate mode)."""
        return len(self.monitor_ids) > 1

    @property
    def layout(self):
        return self.x, self.y, self.w, self.h, self.hz, self.turned

    def contains(self, x, y):
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h

    def __repr__(self):
        kind = "glasses" if self.glasses else "virtual" if self.virtual else "monitor"
        return f"{self.name} {kind} {self.w}x{self.h}@{self.hz} at ({self.x},{self.y})" + \
               (" primary" if self.primary else "")


def list_displays():
    """Every display that is currently part of the desktop."""
    result, index = [], 0
    while True:
        dev = DISPLAY_DEVICEW(cb=C.sizeof(DISPLAY_DEVICEW))
        if not user32.EnumDisplayDevicesW(None, index, C.byref(dev), 0):
            return result
        index += 1
        if not dev.StateFlags & 1:
            continue
        mode = DEVMODEW(dmSize=C.sizeof(DEVMODEW))
        if not user32.EnumDisplaySettingsExW(dev.DeviceName, 0xFFFFFFFF, C.byref(mode), 0):
            continue
        monitors, number = [], 0
        while True:
            mon = DISPLAY_DEVICEW(cb=C.sizeof(DISPLAY_DEVICEW))
            if not user32.EnumDisplayDevicesW(dev.DeviceName, number, C.byref(mon), 1):
                break
            number += 1
            if mon.StateFlags & 1:
                monitors.append(mon.DeviceID)
        result.append(Display(dev.DeviceName, monitors, bool(dev.StateFlags & 4), mode))


def extend():
    """Same as pressing Windows+P and choosing Extend."""
    code = user32.SetDisplayConfig(0, None, 0, None, 0x80 | 0x4)
    if code != 0:
        raise OSError(f"Windows would not switch to Extend (error {code})")


def apply_layout(changes):
    """changes: list of (display name, x, y, w, h, hz, turned), applied together."""
    for name, x, y, w, h, hz, turned in changes:
        mode = DEVMODEW(dmSize=C.sizeof(DEVMODEW), dmFields=0x20 | 0x80 | 0x80000 | 0x100000 | 0x400000,
                        x=x, y=y, width=w, height=h, hz=hz, dmDisplayOrientation=turned)
        code = user32.ChangeDisplaySettingsExW(name, C.byref(mode), None, 0x10000001, None)
        if code != 0:
            raise OSError(f"Windows refused {w}x{h}@{hz} at ({x},{y}) for {name} (code {code})")
    code = user32.ChangeDisplaySettingsExW(None, None, None, 0, None)
    if code != 0:
        raise OSError(f"Windows refused the screen layout (code {code})")


def split_rows(count, columns):
    """Screen numbers row by row, top first: 5 screens, 3 per row -> [[0, 1, 2], [3, 4]]"""
    return [list(range(start, min(start + columns, count))) for start in range(0, count, columns)]


def plan_layout(primary, sizes, columns):
    """Desktop position of each screen: rows above the primary screen, first screen top-left.

    Screens in a row are centred on each other, as they are in the glasses, and each row
    sits as low as it can without covering anything, so the mouse can cross between them.
    """
    spots = [None] * len(sizes)
    below = [(primary.x, primary.y, primary.w, primary.h)]
    for row in reversed(split_rows(len(sizes), columns)):
        left = primary.x + (primary.w - sum(sizes[i][0] for i in row)) // 2
        middle, placed = None, []
        for i in row:
            w, h = sizes[i]
            tops = [y for x, y, bw, _ in below if x < left + w and left < x + bw]
            limit = min(tops) if tops else max(y + bh for _, y, _, bh in below)
            placed.append((i, left, w, h))
            middle = limit - h / 2 if middle is None else min(middle, limit - h / 2)
            left += w
        below = []
        for i, x, w, h in placed:
            spots[i] = (x, int(middle - h / 2))
            below.append((*spots[i], w, h))
    return spots


def driver_present():
    return bool(device_paths(VDD_GUID))


class DriverRefused(OSError):
    """The driver answered no at once. It does this now and then; asking again later works."""


class VirtualDisplays:
    def __init__(self):
        paths = device_paths(VDD_GUID)
        self.handle = open_overlapped(paths[0]) if paths else None
        if not self.handle:
            raise OSError("the Parsec Virtual Display Driver was not found or could not be opened")
        self.indexes = []
        self.monitor_ids = set()
        self._stop = threading.Event()
        # Ping before anything else. The driver's watchdog measures from the last
        # ping it ever received, so a screen added before our first ping would be
        # treated as abandoned and removed a few seconds later.
        self._control(VDD_UPDATE)
        self._thread = threading.Thread(target=self._keep_alive, daemon=True, name="display-keepalive")
        self._thread.start()

    def _control(self, code, data=b""):
        # Deliberately no lock: an add can be held by the driver for 3 seconds
        # and the keep-alive has to continue meanwhile. Buffers are per call.
        inbuf = C.create_string_buffer(data, 32)
        out, done = W.DWORD(), W.DWORD()
        ov = OVERLAPPED(hEvent=k32.CreateEventW(None, True, False, None))
        try:
            ok = k32.DeviceIoControl(self.handle, code, inbuf, 32, C.byref(out), 4, None, C.byref(ov))
            if not ok and C.get_last_error() != 997:
                raise OSError(f"display driver error {C.get_last_error()}")
            if not k32.GetOverlappedResultEx(self.handle, C.byref(ov), C.byref(done), 8000, False):
                error = C.get_last_error()
                k32.CancelIoEx(self.handle, C.byref(ov))
                k32.GetOverlappedResult(self.handle, C.byref(ov), C.byref(done), True)
                if error != 258:        # 258 = it took too long
                    raise DriverRefused(f"the display driver refused (Windows error {error})")
                raise OSError("the display driver did not respond")
            return out.value
        finally:
            k32.CloseHandle(ov.hEvent)

    def _keep_alive(self):
        while not self._stop.wait(0.1):
            try:
                self._control(VDD_UPDATE)
            except OSError:
                pass

    def version(self):
        return self._control(VDD_VERSION)

    def _ours(self, before):
        return [d for d in list_displays() if d.virtual and not d.mirrored
                and d.monitor_ids[0] not in before]

    def add(self, count):
        """Plug in virtual monitors one by one, waiting for Windows to show each.

        Returns fewer than asked if the driver refuses twice in a row.
        """
        before = {m for d in list_displays() for m in d.monitor_ids}
        new = []
        for number in range(1, count + 1):
            try:
                self.indexes.append(self._control(VDD_ADD))
            except DriverRefused:
                if not new:
                    raise
                time.sleep(3.2)     # it holds changes for 3 seconds; after that it is ready
                try:
                    self.indexes.append(self._control(VDD_ADD))
                except DriverRefused:
                    break
            start, next_extend, problem = time.monotonic(), 1.0, ""
            while len(new := self._ours(before)) < number:
                waited = time.monotonic() - start
                if waited > 8:
                    raise OSError(f"Windows showed only {len(new)} of {number} virtual screens{problem}")
                if waited > next_extend:        # Windows mirrored it instead
                    next_extend += 3.0
                    try:
                        extend()
                    except OSError as error:
                        problem = f"; {error}"
                time.sleep(0.1)
            self.monitor_ids = {d.monitor_ids[0] for d in new}
            time.sleep(0.4)
        return self._ours(before)[:count]

    def _still_there(self):
        return any(m in self.monitor_ids for d in list_displays() for m in d.monitor_ids)

    def close(self):
        # Without the keep-alive the driver removes our screens itself, one about
        # every 3 seconds. Asking for each removal as well is slower, not faster.
        self._stop.set()
        self._thread.join(12)
        end = time.monotonic() + 5 + 4 * len(self.indexes)
        while time.monotonic() < end and self._still_there():
            time.sleep(0.1)
        for index in self.indexes if self._still_there() else []:
            try:
                self._control(VDD_REMOVE, bytes([index >> 8 & 0xFF, index & 0xFF]))
            except OSError:
                pass
        self.indexes = []
        if self.handle:
            k32.CloseHandle(self.handle)
            self.handle = None


def add_screens(count):
    """Return (VirtualDisplays, displays), trying a second time from scratch."""
    # Let screens left by a crashed run finish disappearing before we ping again.
    end = time.monotonic() + 12
    while time.monotonic() < end and any(d.virtual for d in list_displays()):
        time.sleep(0.2)
    for attempt in (1, 2):
        vdd = VirtualDisplays()
        try:
            time.sleep(0.3)
            return vdd, vdd.add(count)
        except BaseException as error:
            vdd.close()
            if attempt == 2 or not isinstance(error, OSError):
                raise
            print(f"  {error}; trying once more...")
            time.sleep(3)


def restore(original, timeout=8):
    """Wait for our virtual monitors to vanish, then put the others back."""
    end = time.monotonic() + timeout
    wanted = {m for o in original for m in o.monitor_ids}
    while time.monotonic() < end and any(set(d.monitor_ids) - wanted for d in list_displays()):
        time.sleep(0.2)
    time.sleep(0.5)
    now = {d.name: d for d in list_displays()}
    changes = [(o.name, *o.layout) for o in original
               if o.name in now and now[o.name].layout != o.layout]
    if changes:
        apply_layout(changes)
