"""Head tracking for the original XREAL Air, using only Windows' built-in HID API.

Only the motion-sensor interface (number 3) is opened. The commands sent are
"stream off", "read calibration" and "stream on"; nothing is written to the
glasses' memory. Protocol facts come from ar-drivers-rs and nrealAirLinuxDriver
(both MIT licensed).

Axes: x = right, y = up, z = towards the wearer (right-handed).
Quaternions are (w, x, y, z) and rotate head coordinates into the room.
"""
import ctypes as C
import json
import math
import struct
import threading
import time
import zlib
from ctypes import wintypes as W

VID = 0x3318
AIR_PIDS = {0x0424: "XREAL Air", 0x0428: "XREAL Air 2", 0x0432: "XREAL Air 2 Pro"}
GRAVITY = 9.81

# ---------------------------------------------------------------- quaternions


def q_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw)


def q_conj(q):
    return (q[0], -q[1], -q[2], -q[3])


def q_norm(q):
    n = math.sqrt(sum(c * c for c in q))
    return tuple(c / n for c in q) if n > 1e-12 else (1.0, 0.0, 0.0, 0.0)


def q_from_rotvec(x, y, z):
    angle = math.sqrt(x * x + y * y + z * z)
    if angle < 1e-9:
        return q_norm((1.0, x / 2, y / 2, z / 2))
    s = math.sin(angle / 2) / angle
    return (math.cos(angle / 2), x * s, y * s, z * s)


def q_rotate(q, v):
    w, x, y, z = q
    vx, vy, vz = v
    tx, ty, tz = 2 * (y * vz - z * vy), 2 * (z * vx - x * vz), 2 * (x * vy - y * vx)
    return (vx + w * tx + y * tz - z * ty,
            vy + w * ty + z * tx - x * tz,
            vz + w * tz + x * ty - y * tx)


def yaw_pitch(q):
    """Direction the wearer faces: yaw positive to the left, pitch positive up."""
    fx, fy, fz = q_rotate(q, (0.0, 0.0, -1.0))
    return math.atan2(-fx, -fz), math.asin(max(-1.0, min(1.0, fy)))


# --------------------------------------------------------------------- fusion


class Fusion:
    """Gyro integration, gravity levelling, and gyro-bias learning at rest."""

    STILL_RATE = math.radians(1.5)   # allowed wobble around the mean
    MAX_BIAS = math.radians(5.0)     # a larger steady rate is real movement
    STILL_TIME = 0.75

    def __init__(self, bias=(0.0, 0.0, 0.0)):
        self.q = (1.0, 0.0, 0.0, 0.0)
        self.bias = tuple(bias)
        self.rate = (0.0, 0.0, 0.0)
        self.levelled = False
        self.samples = 0
        self._reset_window()

    def _reset_window(self):
        self._n, self._t = 0, 0.0
        self._sum = [0.0, 0.0, 0.0]
        self._lo = [1e9] * 3
        self._hi = [-1e9] * 3

    def _learn_bias(self, gyro, dt):
        self._n += 1
        self._t += dt
        for i in range(3):
            g = gyro[i]
            self._sum[i] += g
            self._lo[i] = min(self._lo[i], g)
            self._hi[i] = max(self._hi[i], g)
            if self._hi[i] - self._lo[i] > 2 * self.STILL_RATE:
                self._reset_window()
                return
        if self._t >= self.STILL_TIME:
            mean = [s / self._n for s in self._sum]
            if max(abs(m) for m in mean) < self.MAX_BIAS:
                # Once a bias is known, only move part of the way: a very slow
                # deliberate head turn must not be learned as drift.
                close = max(abs(m - b) for m, b in zip(mean, self.bias)) < math.radians(0.3)
                k = 0.5 if close or self.samples < 5000 else 0.05
                self.bias = tuple(b + k * (m - b) for m, b in zip(mean, self.bias))
            self._reset_window()

    def update(self, gyro, accel, dt):
        self.samples += 1
        self._learn_bias(gyro, dt)
        w = tuple(g - b for g, b in zip(gyro, self.bias))
        k = min(1.0, dt / 0.004)     # ~4 ms smoothing, used for prediction only
        self.rate = tuple(r + k * (n - r) for r, n in zip(self.rate, w))
        q = q_mul(self.q, q_from_rotvec(w[0] * dt, w[1] * dt, w[2] * dt))

        norm = math.sqrt(sum(a * a for a in accel))
        if 0.85 * GRAVITY < norm < 1.15 * GRAVITY:
            ux, uy, uz = q_rotate(q, tuple(a / norm for a in accel))
            if not self.levelled:
                angle = math.acos(max(-1.0, min(1.0, uy)))
                s = math.hypot(ux, uz)
                fix = (-uz / s * angle, 0.0, ux / s * angle) if s > 1e-6 else (angle, 0.0, 0.0)
                self.levelled = True
            else:
                gain = 0.5 * dt      # gentle: about a 2 second time constant
                fix = (-uz * gain, 0.0, ux * gain)
            q = q_mul(q_from_rotvec(*fix), q)
        self.q = q_norm(q)

    def predict(self, seconds):
        r = self.rate
        return q_mul(self.q, q_from_rotvec(r[0] * seconds, r[1] * seconds, r[2] * seconds))


# ------------------------------------------------------------------- protocol


def build_command(cmd, data=b""):
    body = struct.pack("<HB", len(data) + 3, cmd) + data
    return (b"\xaa" + struct.pack("<I", zlib.crc32(body)) + body).ljust(64, b"\0")


def parse_reply(packet):
    """Return (command id, data), or None if this is not a command reply."""
    if len(packet) < 8 or packet[0] != 0xAA:
        return None
    length = struct.unpack_from("<H", packet, 5)[0]
    if length < 3 or 5 + length > len(packet):
        return None
    return packet[7], bytes(packet[8:5 + length])


def _i24(b, o):
    return int.from_bytes(b[o:o + 3], "little", signed=True)


def parse_motion(packet):
    """Return (timestamp in ns, gyro rad/s, accel m/s^2), or None."""
    if len(packet) < 45 or packet[0] != 1 or packet[1] != 2:
        return None
    stamp, gm, gd = struct.unpack_from("<QHI", packet, 4)
    am, ad = struct.unpack_from("<HI", packet, 27)
    if not gd or not ad:
        return None
    g = math.radians(gm / gd)
    a = am / ad * GRAVITY
    return (stamp,
            (-_i24(packet, 18) * g, _i24(packet, 24) * g, _i24(packet, 21) * g),
            (-_i24(packet, 33) * a, _i24(packet, 39) * a, _i24(packet, 36) * a))


def fov_from_config(config):
    """Vertical field of view in degrees from factory calibration, if sensible."""
    try:
        display = config["display"]
        height = float(display["resolution"][1])
        fy = (float(display["k_left_display"][4]) + float(display["k_right_display"][4])) / 2
        fov = math.degrees(2 * math.atan(height / 2 / fy))
        return fov if 18 < fov < 32 else None
    except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError):
        return None


# ---------------------------------------------------------------- Windows HID

k32 = C.WinDLL("kernel32", use_last_error=True)
hid = C.WinDLL("hid", use_last_error=True)
setupapi = C.WinDLL("setupapi", use_last_error=True)


class GUID(C.Structure):
    _fields_ = [("a", W.DWORD), ("b", W.WORD), ("c", W.WORD), ("d", C.c_ubyte * 8)]

    @classmethod
    def parse(cls, text):
        import uuid
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class OVERLAPPED(C.Structure):
    _fields_ = [("Internal", C.c_size_t), ("InternalHigh", C.c_size_t),
                ("Offset", W.DWORD), ("OffsetHigh", W.DWORD), ("hEvent", W.HANDLE)]


class _InterfaceData(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("guid", GUID), ("flags", W.DWORD), ("reserved", C.c_size_t)]


class _HidAttributes(C.Structure):
    _fields_ = [("Size", W.ULONG), ("VendorID", W.USHORT),
                ("ProductID", W.USHORT), ("VersionNumber", W.USHORT)]


INVALID = C.c_void_p(-1).value
k32.CreateFileW.restype = W.HANDLE
k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
k32.CreateEventW.restype = W.HANDLE
k32.CreateEventW.argtypes = [C.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR]
k32.CloseHandle.argtypes = [W.HANDLE]
k32.ReadFile.argtypes = [W.HANDLE, C.c_void_p, W.DWORD, C.c_void_p, C.POINTER(OVERLAPPED)]
k32.WriteFile.argtypes = [W.HANDLE, C.c_void_p, W.DWORD, C.c_void_p, C.POINTER(OVERLAPPED)]
k32.GetOverlappedResult.argtypes = [W.HANDLE, C.POINTER(OVERLAPPED), C.POINTER(W.DWORD), W.BOOL]
k32.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
k32.CancelIoEx.argtypes = [W.HANDLE, C.POINTER(OVERLAPPED)]
setupapi.SetupDiGetClassDevsW.restype = W.HANDLE
setupapi.SetupDiGetClassDevsW.argtypes = [C.POINTER(GUID), W.LPCWSTR, W.HWND, W.DWORD]
setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    W.HANDLE, C.c_void_p, C.POINTER(GUID), W.DWORD, C.POINTER(_InterfaceData)]
setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    W.HANDLE, C.POINTER(_InterfaceData), C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p]
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [W.HANDLE]
hid.HidD_GetHidGuid.argtypes = [C.POINTER(GUID)]
hid.HidD_GetAttributes.argtypes = [W.HANDLE, C.POINTER(_HidAttributes)]
hid.HidD_SetNumInputBuffers.argtypes = [W.HANDLE, W.ULONG]


def device_paths(guid):
    """Paths of every present device that offers the given interface."""
    info = setupapi.SetupDiGetClassDevsW(C.byref(guid), None, None, 0x12)
    if info in (None, INVALID):
        return []
    paths = []
    try:
        index = 0
        while True:
            data = _InterfaceData(cbSize=C.sizeof(_InterfaceData))
            if not setupapi.SetupDiEnumDeviceInterfaces(info, None, C.byref(guid), index, C.byref(data)):
                break
            index += 1
            need = W.DWORD()
            setupapi.SetupDiGetDeviceInterfaceDetailW(info, C.byref(data), None, 0, C.byref(need), None)
            buf = C.create_string_buffer(max(need.value, 8))
            C.cast(buf, C.POINTER(W.DWORD))[0] = 8
            if setupapi.SetupDiGetDeviceInterfaceDetailW(info, C.byref(data), buf, need, None, None):
                paths.append(C.wstring_at(C.addressof(buf) + 4))
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(info)
    return paths


def open_overlapped(path):
    handle = k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0x40000000, None)
    return None if handle in (None, INVALID) else handle


def find_glasses():
    """Return (path, model name) of the motion-sensor interface, or None."""
    guid = GUID()
    hid.HidD_GetHidGuid(C.byref(guid))
    for path in device_paths(guid):
        low = path.lower()
        if "vid_3318" in low and "mi_03" in low:
            for pid, name in AIR_PIDS.items():
                if f"pid_{pid:04x}" in low:
                    return path, name
    return None


class HidDevice:
    REPORT = 65     # one report-number byte followed by 64 data bytes

    def __init__(self, path):
        self.handle = open_overlapped(path)
        if not self.handle:
            raise OSError(f"could not open the glasses (Windows error {C.get_last_error()}); "
                          "close other XREAL software")
        hid.HidD_SetNumInputBuffers(self.handle, 256)
        self._buf = C.create_string_buffer(self.REPORT)
        self._event = k32.CreateEventW(None, True, False, None)

    def _finish(self, ok, ov, timeout_ms):
        if not ok and C.get_last_error() != 997:      # ERROR_IO_PENDING
            raise OSError(f"glasses disconnected (Windows error {C.get_last_error()})")
        done = W.DWORD()
        if k32.WaitForSingleObject(self._event, timeout_ms) != 0:
            k32.CancelIoEx(self.handle, C.byref(ov))
            # Wait for the cancel so Windows stops using our buffer.
            if not k32.GetOverlappedResult(self.handle, C.byref(ov), C.byref(done), True):
                return 0
            return done.value
        if not k32.GetOverlappedResult(self.handle, C.byref(ov), C.byref(done), False):
            raise OSError(f"glasses disconnected (Windows error {C.get_last_error()})")
        return done.value

    def read(self, timeout_ms=250):
        ov = OVERLAPPED(hEvent=self._event)
        ok = k32.ReadFile(self.handle, self._buf, self.REPORT, None, C.byref(ov))
        count = self._finish(ok, ov, timeout_ms)
        return self._buf.raw[1:count] if count else b""

    def write(self, packet):
        data = C.create_string_buffer(b"\0" + packet, self.REPORT)
        ov = OVERLAPPED(hEvent=self._event)
        ok = k32.WriteFile(self.handle, data, self.REPORT, None, C.byref(ov))
        if not self._finish(ok, ov, 1000):
            raise OSError("the glasses did not accept a command")

    def command(self, cmd, data=b""):
        self.write(build_command(cmd, data))
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            reply = parse_reply(self.read())
            if reply and reply[0] == cmd:
                return reply[1]
        raise OSError(f"the glasses did not answer command 0x{cmd:02x}")

    def close(self):
        if self.handle:
            k32.CloseHandle(self.handle)
            k32.CloseHandle(self._event)
            self.handle = None


# ------------------------------------------------------------------- trackers


class GlassesTracker(threading.Thread):
    """Reads the glasses on its own thread and reconnects if they are replugged."""

    def __init__(self):
        super().__init__(daemon=True, name="glasses")
        self.fusion = Fusion()
        self.status = "looking for the glasses"
        self.connected = False
        self.vertical_fov = None
        self.last_accel = (0.0, 0.0, 0.0)
        self._stopping = threading.Event()
        self._last_sample = 0.0

    def _read_config(self, device):
        length = int.from_bytes(device.command(0x14)[:4], "little")
        if not 0 < length < 200_000:
            return {}
        raw = b""
        while len(raw) < length:
            part = device.command(0x15)
            if not part:
                break
            raw += part
        return json.loads(raw[:length].decode("utf-8", "replace").rstrip("\0"))

    def _session(self, path, name):
        device = HidDevice(path)
        try:
            device.command(0x19, b"\0")
            try:
                config = self._read_config(device)
                self.vertical_fov = fov_from_config(config)
            except (OSError, ValueError):
                pass        # optional: bias is learned and the FOV has a default
            device.command(0x19, b"\1")
            previous, silent = None, 0
            while not self._stopping.is_set():
                packet = device.read()
                if not packet:
                    silent += 1
                    if silent > 8:
                        raise OSError("the glasses stopped sending motion data")
                    continue
                motion = parse_motion(packet)
                if motion is None:
                    continue
                silent = 0
                stamp, gyro, accel = motion
                if previous is not None and 0 < stamp - previous < 100_000_000:
                    self.fusion.update(gyro, accel, (stamp - previous) / 1e9)
                    self.last_accel = accel
                    self._last_sample = time.perf_counter()
                    self.connected = True
                    self.status = f"{name} connected"
                previous = stamp
            device.command(0x19, b"\0")
        finally:
            self.connected = False
            device.close()

    def run(self):
        while not self._stopping.is_set():
            found = find_glasses()
            if found:
                try:
                    self._session(*found)
                except OSError as error:
                    self.status = str(error)
            else:
                self.status = "glasses not found over USB"
            self._stopping.wait(1.0)

    def pose(self, lead_seconds):
        # If data pauses, hold the last pose instead of extrapolating onwards.
        if time.perf_counter() - self._last_sample > 0.1:
            return self.fusion.q
        return self.fusion.predict(lead_seconds)

    def stop(self):
        self._stopping.set()
        if self.is_alive():
            self.join(3)


class SimulatedTracker:
    """A slow look-around, for trying the program without glasses."""
    connected, status, vertical_fov = True, "simulated head movement", None

    def start(self):
        self.t0 = time.perf_counter()

    def pose(self, lead_seconds):
        t = time.perf_counter() - self.t0 + lead_seconds
        yaw, pitch = 0.6 * math.sin(t * 0.8), 0.08 * math.sin(t * 1.3)
        return q_mul(q_from_rotvec(0, yaw, 0), q_from_rotvec(pitch, 0, 0))

    def stop(self):
        pass
