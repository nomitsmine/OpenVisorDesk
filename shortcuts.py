"""Keyboard shortcuts as text, such as Ctrl+Alt+Home, and back again."""
import ctypes as C
from ctypes import wintypes as W

user32 = C.WinDLL("user32", use_last_error=True)
user32.RegisterHotKey.argtypes = [W.HWND, C.c_int, W.UINT, W.UINT]
user32.UnregisterHotKey.argtypes = [W.HWND, C.c_int]

MODIFIERS = {"Ctrl": 2, "Alt": 1, "Shift": 4, "Win": 8}
KEYS = {"Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22, "Insert": 0x2D, "Delete": 0x2E,
        "Left": 0x25, "Up": 0x26, "Right": 0x27, "Down": 0x28, "Space": 0x20, "Enter": 0x0D,
        "Backspace": 0x08, "Pause": 0x13, "Plus": 0xBB, "Comma": 0xBC, "Minus": 0xBD, "Period": 0xBE,
        **{chr(c): c for c in range(ord("A"), ord("Z") + 1)}, **{str(n): 0x30 + n for n in range(10)},
        **{f"F{n}": 0x6F + n for n in range(1, 25)}, **{f"Num{n}": 0x60 + n for n in range(10)}}
NAMES = {code: name for name, code in KEYS.items()}


def parse(text):
    """Return (modifier bits, key code). At least two modifiers, so typing is never caught."""
    *modifiers, key = text.split("+")
    if key not in KEYS or any(m not in MODIFIERS for m in modifiers) or len(set(modifiers)) < 2:
        raise ValueError(f"{text} is not a usable shortcut")
    return sum(MODIFIERS[m] for m in set(modifiers)), KEYS[key]


def text_of(modifiers, key):
    return "+".join([name for name, bit in MODIFIERS.items() if modifiers & bit] + [NAMES[key]])


def pressed_modifiers():
    down = lambda code: user32.GetAsyncKeyState(code) & 0x8000
    return ((2 if down(0x11) else 0) | (1 if down(0x12) else 0) | (4 if down(0x10) else 0)
            | (8 if down(0x5B) or down(0x5C) else 0))


def is_free(text):
    """Whether no other program has claimed this shortcut."""
    if not user32.RegisterHotKey(None, 0x7001, *parse(text)):
        return False
    user32.UnregisterHotKey(None, 0x7001)
    return True
