"""The icon beside the clock. It has its own thread and only reports what was clicked."""
import ctypes as C
import threading
from ctypes import wintypes as W

user32 = C.WinDLL("user32", use_last_error=True)
shell32 = C.WinDLL("shell32", use_last_error=True)
k32 = C.WinDLL("kernel32", use_last_error=True)

CLASS = "OpenVisorDeskTray"
CLICKED, SHOW, CLOSE = 0x8001, 0x8002, 0x0010
WNDPROC = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASSW(C.Structure):
    _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("a", C.c_int), ("b", C.c_int),
                ("instance", W.HANDLE), ("icon", W.HANDLE), ("cursor", W.HANDLE),
                ("brush", W.HANDLE), ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]


class ICONDATA(C.Structure):
    _fields_ = [("size", W.DWORD), ("hwnd", W.HWND), ("id", W.UINT), ("flags", W.UINT), ("message", W.UINT),
                ("icon", W.HANDLE), ("tip", W.WCHAR * 128), ("state", W.DWORD), ("state_mask", W.DWORD),
                ("info", W.WCHAR * 256), ("version", W.UINT), ("title", W.WCHAR * 64), ("info_flags", W.DWORD),
                ("guid", C.c_ubyte * 16), ("balloon_icon", W.HANDLE)]


user32.DefWindowProcW.restype = C.c_ssize_t
user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.CreateWindowExW.restype = W.HWND
user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int,
                                   C.c_int, W.HWND, W.HANDLE, W.HANDLE, C.c_void_p]
user32.LoadImageW.restype = W.HANDLE
user32.LoadImageW.argtypes = [W.HANDLE, W.LPCWSTR, W.UINT, C.c_int, C.c_int, W.UINT]
user32.CreatePopupMenu.restype = W.HANDLE
user32.AppendMenuW.argtypes = [W.HANDLE, W.UINT, C.c_size_t, W.LPCWSTR]
user32.SetMenuDefaultItem.argtypes = [W.HANDLE, W.UINT, W.UINT]
user32.TrackPopupMenu.argtypes = [W.HANDLE, W.UINT, C.c_int, C.c_int, C.c_int, W.HWND, C.c_void_p]
user32.DestroyMenu.argtypes = [W.HANDLE]
user32.DestroyWindow.argtypes = [W.HWND]
user32.SetForegroundWindow.argtypes = [W.HWND]
user32.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.FindWindowW.restype = W.HWND
user32.FindWindowW.argtypes = [W.LPCWSTR, W.LPCWSTR]
user32.GetMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
shell32.Shell_NotifyIconW.argtypes = [W.DWORD, C.POINTER(ICONDATA)]
k32.GetModuleHandleW.restype = W.HANDLE
k32.GetModuleHandleW.argtypes = [W.LPCWSTR]


def show_running_copy():
    """Ask an app that is already open to show its window. True if there was one."""
    hwnd = user32.FindWindowW(CLASS, None)
    if hwnd:
        user32.AllowSetForegroundWindow(-1)
        user32.PostMessageW(hwnd, SHOW, 0, 0)
    return bool(hwnd)


class Tray(threading.Thread):
    """report(action) is called with open, toggle, recenter or quit."""

    def __init__(self, icon_file, name, report):
        super().__init__(daemon=True, name="tray")
        self.icon_file, self.app_name, self.report = icon_file, name, report
        self.running = self.can_start = False       # kept up to date by the control window
        self.hwnd = None
        self.ready = threading.Event()

    def run(self):
        self._proc = WNDPROC(self._message)
        instance = k32.GetModuleHandleW(None)
        user32.RegisterClassW(C.byref(WNDCLASSW(proc=self._proc, instance=instance, name=CLASS)))
        self.hwnd = user32.CreateWindowExW(0, CLASS, self.app_name, 0, 0, 0, 0, 0, None, None, instance, None)
        self._explorer_restarted = user32.RegisterWindowMessageW("TaskbarCreated")
        size = user32.GetSystemMetrics(49)      # small icon size at this scaling
        self.data = ICONDATA(size=C.sizeof(ICONDATA), hwnd=self.hwnd, id=1, flags=7, message=CLICKED,
                             icon=user32.LoadImageW(None, self.icon_file, 1, size, size, 0x10), tip=self.app_name)
        self.added = bool(shell32.Shell_NotifyIconW(0, C.byref(self.data)))
        self.ready.set()
        message = W.MSG()
        while user32.GetMessageW(C.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(C.byref(message))
            user32.DispatchMessageW(C.byref(message))

    def _message(self, hwnd, message, wparam, lparam):
        if message == CLICKED:
            if lparam in (0x0202, 0x0405):      # left click, or a click on our notice
                self.report("open")
            elif lparam == 0x0205:
                self._menu()
            return 0
        if message == SHOW:
            self.report("open")
            return 0
        if message == CLOSE:
            shell32.Shell_NotifyIconW(2, C.byref(self.data))
            user32.DestroyWindow(hwnd)
            user32.PostQuitMessage(0)
            return 0
        if message == getattr(self, "_explorer_restarted", None):
            shell32.Shell_NotifyIconW(0, C.byref(self.data))
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _menu(self):
        menu, point = user32.CreatePopupMenu(), W.POINT()
        grey = lambda on: 0 if on else 1
        user32.AppendMenuW(menu, 0, 1, f"Open {self.app_name}")
        user32.SetMenuDefaultItem(menu, 1, 0)
        user32.AppendMenuW(menu, 0x800, 0, None)
        user32.AppendMenuW(menu, grey(self.running or self.can_start), 2, "Stop" if self.running else "Start")
        user32.AppendMenuW(menu, grey(self.running), 3, "Recenter")
        user32.AppendMenuW(menu, 0x800, 0, None)
        user32.AppendMenuW(menu, 0, 4, "Quit")
        user32.GetCursorPos(C.byref(point))
        user32.SetForegroundWindow(self.hwnd)       # so that clicking elsewhere closes the menu
        choice = user32.TrackPopupMenu(menu, 0x0180, point.x, point.y, 0, self.hwnd, None)
        user32.DestroyMenu(menu)
        if choice:
            self.report(("open", "toggle", "recenter", "quit")[choice - 1])

    def notice(self, text):
        if self.ready.wait(2):
            data = ICONDATA.from_buffer_copy(self.data)
            data.flags, data.title, data.info, data.info_flags = 0x10, self.app_name, text, 0
            shell32.Shell_NotifyIconW(1, C.byref(data))

    def close(self):
        if self.is_alive() and self.ready.wait(2):
            user32.PostMessageW(self.hwnd, CLOSE, 0, 0)
            self.join(2)
