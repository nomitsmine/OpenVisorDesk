"""The control window. The drawing runs in its own process (main.py), so this
window can never slow the glasses down, and closing it always tidies up."""
import copy
import ctypes as C
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, simpledialog, ttk

import appinfo
import displays
import main
import shortcuts
import tracking
import tray

HERE = os.path.dirname(os.path.abspath(__file__))
BACK, CARD, FIELD, LINE = "#12151f", "#1b2030", "#252c40", "#323b54"
TEXT, SOFT, BLUE, GREEN, AMBER, RED = "#eef1f8", "#9aa5bf", "#4c8dff", "#5fd6a8", "#f0b75a", "#f07a7a"
SIZES = {"1280 x 720": (1280, 720), "1920 x 1080": (1920, 1080), "1920 x 1200": (1920, 1200),
         "2560 x 1440": (2560, 1440), "3840 x 2160": (3840, 2160),
         "Ultrawide 2560 x 1080": (2560, 1080), "Ultrawide 3440 x 1440": (3440, 1440),
         "Ultrawide 3840 x 1080": (3840, 1080),
         "Portrait 1080 x 1920": (1080, 1920), "Portrait 1440 x 2560": (1440, 2560)}
ACTION_NAMES = {"recenter": "Recenter where you are looking", "closer": "Bring the screens closer",
                "further": "Push the screens away", "follow": "Screens follow your head, on or off",
                "quit": "Stop and put your screens back"}
# What a saved setup remembers. The first group needs a restart to take effect.
SCREEN_KEYS = ("screens", "columns", "width", "height", "refresh", "sizes")
SETUP_KEYS = SCREEN_KEYS + ("distance", "gap_degrees", "curve", "focus_zoom")
STARTERS = {
    "Work: 3 screens": {},
    "Movie: 1 big screen": {"screens": 1},
    "Curved ultrawide": {"screens": 1, "sizes": [[3840, 1080]], "curve": 1.0, "distance": 1.5},
    "Portrait sides": {"sizes": [[1080, 1920], None, [1080, 1920]], "distance": 1.8},
}


def size_name(size):
    """The menu text for a size, also for one typed into config.json by hand."""
    name = next((name for name, known in SIZES.items() if known == tuple(size)), None)
    if name is None:
        name = f"{size[0]} x {size[1]}"
        SIZES[name] = tuple(size)
    return name


class Engine:
    """main.py running in the background; its messages arrive in a queue."""

    def __init__(self, messages, options=()):
        python = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(python):
            python = sys.executable
        self.process = subprocess.Popen(
            [python, "-u", "-B", os.path.join(HERE, "main.py"), "--control", *options],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, creationflags=0x08000000)
        threading.Thread(target=self._read, args=(messages,), daemon=True).start()

    def _read(self, messages):
        for line in self.process.stdout:
            messages.put(("line", line.rstrip()))
        messages.put(("ended", self.process.wait()))

    def send(self, text):
        try:
            self.process.stdin.write(text + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError):
            pass        # it has already ended


def look():
    """What is connected right now. Reads only; changes nothing."""
    screens = displays.list_displays()
    glasses = next((d for d in screens if d.glasses), None)
    usb = tracking.find_glasses()
    if glasses is None:
        screen = ("bad", "Not connected as a screen")
    elif glasses.primary and not glasses.mirrored:
        screen = ("bad", "Set as the main display")
    else:
        screen = ("good", f"{glasses.w} x {glasses.h} at {glasses.hz} Hz")
    return {"screen": screen,
            "sensor": ("good", f"{usb[1]} found") if usb else ("bad", "Not found over USB"),
            "driver": ("good", "Installed") if displays.driver_present() else ("bad", "Not installed")}


class App:
    def __init__(self):
        self.root = root = tk.Tk()
        self.scale = root.winfo_fpixels("1i") / 96
        self.messages = queue.Queue()
        self.engine = None
        self.state = "idle"         # idle, starting, running, stopping
        self.closing = self.previewing = False
        self._restart = None        # a setup was picked while running: start again after stopping
        self._reason = ""           # why we stopped by ourselves
        self._good = self._gone = 0     # ready checks in a row with and without the glasses
        self._armed = False         # start by itself only after the glasses were seen to be away
        self._hidden_before = False
        self.last_line = ""
        self.found = {}
        self._save_job = None
        self.warning = None
        try:
            self.config = main.load_config()
        except SystemExit as error:
            self.config, self.warning = copy.deepcopy(main.DEFAULTS), f"{error}\nUsing the default settings."

        root.title(appinfo.NAME)
        root.configure(bg=BACK)
        root.resizable(False, False)
        self.icon = tk.PhotoImage(file=os.path.join(HERE, "icon.png"))
        root.iconphoto(True, self.icon)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.setups = self._load_setups()
        self.tray = tray.Tray(os.path.join(HERE, "icon.ico"), appinfo.NAME,
                              lambda action: self.messages.put(("tray", action)))
        self.tray.start()
        self._style()
        self._build()
        self.refresh()
        root.update_idletasks()
        x = (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2
        y = max(0, (root.winfo_screenheight() - root.winfo_reqheight()) // 2 - self.px(30))
        root.geometry(f"+{x}+{y}")

        self._stop_looking = threading.Event()
        threading.Thread(target=self._look_loop, daemon=True).start()
        root.after(50, self._pump)
        if self.warning:
            root.after(200, lambda: messagebox.showwarning(appinfo.NAME, self.warning))

    def px(self, n):
        return round(n * self.scale)

    # ------------------------------------------------------------------ looks

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=CARD, foreground=TEXT, font=("Segoe UI", 10), borderwidth=0)
        for name, back, fore, hover in (("Main", BLUE, "#ffffff", "#6aa1ff"), ("Stop", "#c94f5b", "#ffffff", "#dc6672"),
                                        ("Plain", FIELD, TEXT, LINE)):
            style.configure(f"{name}.TButton", background=back, foreground=fore, relief="flat",
                            focuscolor=back, padding=(self.px(12), self.px(7)))
            style.map(f"{name}.TButton", background=[("disabled", FIELD), ("active", hover), ("focus", hover)],
                      foreground=[("disabled", "#66708a")])
        big = ("Segoe UI Semibold", 13)
        style.configure("Main.TButton", font=big, padding=self.px(11))
        style.configure("Stop.TButton", font=big, padding=self.px(11))
        style.configure("Horizontal.TScale", background=BLUE, troughcolor=FIELD, lightcolor=FIELD,
                        darkcolor=FIELD, bordercolor=CARD, gripcount=0, sliderlength=self.px(16))
        style.map("Horizontal.TScale", background=[("disabled", LINE), ("active", "#6aa1ff")],
                  lightcolor=[], darkcolor=[])
        style.configure("TCombobox", fieldbackground=FIELD, background=FIELD, foreground=TEXT, arrowcolor=TEXT,
                        bordercolor=LINE, lightcolor=FIELD, darkcolor=FIELD, padding=self.px(4))
        style.map("TCombobox", fieldbackground=[("disabled", CARD), ("readonly", FIELD)],
                  foreground=[("disabled", "#66708a")], selectbackground=[("readonly", FIELD)],
                  selectforeground=[("disabled", "#66708a"), ("readonly", TEXT)],
                  bordercolor=[("focus", BLUE)])
        style.configure("TCheckbutton", background=CARD, foreground=TEXT, indicatorbackground=FIELD,
                        indicatorforeground=TEXT, indicatorsize=self.px(13),
                        indicatormargin=(0, 0, self.px(8), 0))
        style.map("TCheckbutton", background=[("active", CARD)], indicatorbackground=[("selected", BLUE)])
        style.configure("TNotebook", background=BACK, bordercolor=BACK, lightcolor=BACK, darkcolor=BACK,
                        tabmargins=0)
        style.configure("TNotebook.Tab", background=BACK, foreground=SOFT, bordercolor=BACK, lightcolor=BACK,
                        darkcolor=BACK, padding=(self.px(13), self.px(7)), focuscolor=CARD)
        style.map("TNotebook.Tab", background=[("selected", CARD), ("active", FIELD)],
                  foreground=[("selected", TEXT)], lightcolor=[("selected", CARD)],
                  bordercolor=[("selected", CARD)], expand=[("selected", (0, 0, 0, 0))],
                  padding=[("selected", (self.px(13), self.px(7)))])
        for option, value in (("background", FIELD), ("foreground", TEXT), ("selectBackground", BLUE)):
            self.root.option_add(f"*TCombobox*Listbox.{option}", value)

    def _label(self, parent, text="", size=10, color=TEXT, bold=False, **options):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, anchor="w", justify="left",
                        font=("Segoe UI Semibold" if bold else "Segoe UI", size), **options)

    def _card(self, parent, title):
        card = tk.Frame(parent, bg=CARD, padx=self.px(16), pady=self.px(10))
        card.pack(fill="x", pady=(0, self.px(10)))
        self._label(card, title, 11, bold=True).pack(fill="x", pady=(0, self.px(6)))
        return card

    def _button(self, parent, text, command, style="Plain"):
        return ttk.Button(parent, text=text, command=command, style=f"{style}.TButton")

    # ----------------------------------------------------------------- window

    def _build(self):
        pad = self.px(18)
        top = tk.Frame(self.root, bg=BACK, padx=pad, pady=self.px(11))
        top.pack(fill="x")
        shrink = max(1, round(self.icon.width() / self.px(46)))
        self.small_icon = self.icon.subsample(shrink)
        tk.Label(top, image=self.small_icon, bg=BACK).pack(side="left", padx=(0, self.px(12)))
        words = tk.Frame(top, bg=BACK)
        words.pack(side="left")
        self._label(words, appinfo.NAME, 17, bold=True).pack(fill="x")
        self._label(words, appinfo.TAGLINE, 10, SOFT).pack(fill="x")
        self._button(top, "Help", self.help).pack(side="right")
        if appinfo.DONATE_URL:
            self._button(top, "Donate", lambda: webbrowser.open(appinfo.DONATE_URL)).pack(
                side="right", padx=self.px(8))

        body = tk.Frame(self.root, bg=BACK, padx=pad)
        body.pack(fill="both")
        left, right = tk.Frame(body, bg=BACK), tk.Frame(body, bg=BACK)
        left.pack(side="left", fill="y", padx=(0, self.px(14)))
        right.pack(side="left", fill="y")
        self._build_left(left)
        self._build_right(right)

        self.log_window = tk.Toplevel(self.root, bg=BACK)
        self.log_window.title(f"{appinfo.NAME} messages")
        self.log_window.protocol("WM_DELETE_WINDOW", self.toggle_log)
        self.log_window.withdraw()
        self.log = tk.Text(self.log_window, height=16, bg="#0c0e15", fg=SOFT, relief="flat", wrap="word", width=90,
                           font=("Consolas", 9), padx=self.px(10), pady=self.px(8), state="disabled")
        self.log.pack(fill="both", expand=True)

    def _build_left(self, left):
        card = self._card(left, "Ready check")
        tk.Frame(card, bg=CARD, width=self.px(365), height=1).pack()      # keeps the width steady
        self.lights = {}
        for key, name in (("screen", "Glasses screen"), ("sensor", "Head tracking"), ("driver", "Display driver")):
            row = tk.Frame(card, bg=CARD)
            row.pack(fill="x", pady=self.px(3))
            dot = tk.Label(row, text="\u25cf", bg=CARD, fg=SOFT, font=("Segoe UI", 11))
            dot.pack(side="left", padx=(0, self.px(8)))
            self._label(row, name, width=14).pack(side="left")
            text = self._label(row, "Checking...", color=SOFT, width=26)
            text.pack(side="left")
            self.lights[key] = dot, text
        self.advice = self._label(card, "", color=AMBER, wraplength=self.px(360), height=2)
        self.advice.configure(anchor="nw")
        self.advice.pack(fill="x", pady=(self.px(6), 0))
        self.driver_button = self._button(card, "Get the display driver",
                                          lambda: webbrowser.open(appinfo.DRIVER_URL))

        card = self._card(left, "Virtual screens")
        self.start_button = self._button(card, "Start", self.start, "Main")
        self.start_button.pack(fill="x")
        self.preview_button = self._button(card, "Try it without glasses", lambda: self.start(preview=True))
        self.preview_button.pack(fill="x", pady=(self.px(8), 0))
        self.status = self._label(card, "", color=SOFT, wraplength=self.px(360), height=2)
        self.status.configure(anchor="nw")
        self.status.pack(fill="x", pady=(self.px(8), 0))

        card = self._card(left, "While it is running")
        grid = tk.Frame(card, bg=CARD)
        grid.pack(fill="x")
        self.live_buttons = {}
        for i, (action, name) in enumerate((("recenter", "Recenter"), ("follow", "Follow head: off"),
                                            ("closer", "Closer"), ("further", "Further"))):
            button = self._button(grid, name, lambda a=action: self.engine and self.engine.send(a))
            button.grid(row=i // 2, column=i % 2, sticky="ew", padx=(0, self.px(8)) if i % 2 == 0 else 0,
                        pady=(0, self.px(8)))
            self.live_buttons[action] = button
        grid.columnconfigure((0, 1), weight=1, uniform="half")
        self.log_button = self._button(card, "Show messages", self.toggle_log)
        self.log_button.pack(fill="x")

    def _build_right(self, right):
        bar = tk.Frame(right, bg=CARD, padx=self.px(16), pady=self.px(10))
        bar.pack(fill="x", pady=(0, self.px(10)))
        self._label(bar, "Setup", 11, bold=True).pack(side="left", padx=(0, self.px(12)))
        self.setup_box = ttk.Combobox(bar, state="readonly", width=20)
        self.setup_box.pack(side="left", fill="x", expand=True)
        self.setup_box.bind("<<ComboboxSelected>>", lambda event: self.use_setup(self.setup_box.get()))
        self.setup_box.bind("<MouseWheel>", lambda event: "break")
        self._button(bar, "Save as", self.save_setup).pack(side="left", padx=self.px(6))
        self.delete_button = self._button(bar, "Delete", self.delete_setup)
        self.delete_button.pack(side="left")
        for button in bar.winfo_children()[2:]:
            button.configure(width=0)

        self.tabs = ttk.Notebook(right)
        self.tabs.pack(fill="both", expand=True, pady=(0, self.px(10)))
        pages = []
        for name in ("Screens", "View", "Shortcuts", "Options"):
            page = tk.Frame(self.tabs, bg=CARD, padx=self.px(16), pady=self.px(12))
            self.tabs.add(page, text=name)
            pages.append(page)
        self._screens_page(pages[0])
        self._view_page(pages[1])
        self._shortcuts_page(pages[2])
        self._options_page(pages[3])
        self._show_settings()

    def _screens_page(self, page):
        self.picture = tk.Canvas(page, width=self.px(370), height=self.px(190), bg=BACK, highlightthickness=0)
        self.picture.pack(fill="x", pady=(0, self.px(6)))
        self._label(page, "Click a screen to give it its own size.", 9, SOFT).pack(fill="x", pady=(0, self.px(6)))
        self.choices = {"screens": self._choice(page, "Number of screens", list("123456")),
                        "columns": self._choice(page, "Screens per row", list("123456")),
                        "size": self._choice(page, "Size of all screens", list(SIZES), 22)}
        self._label(page, "Portrait and ultrawide sizes work best with Distance above 1.\n"
                          "Changes here take effect the next time you press Start.", 9, SOFT).pack(
            fill="x", pady=(self.px(6), 0))

    def _view_page(self, page):
        self.sliders = {}
        self._slider(page, "distance", "Distance", 0.5, 4.0, lambda v: f"{v:.2f}",
                     "At 1.0 one screen fills your view. Higher shows more at once.")
        self._slider(page, "focus_zoom", "Look to zoom", 1.0, 2.5, lambda v: f"{v:.2f}x" if v > 1.004 else "Off",
                     "Enlarges the screen you look at. Needs Distance above 1.")
        self._slider(page, "curve", "Curve", 0, 1, lambda v: f"{v * 100:.0f}%" if v > 0.004 else "Flat")
        self._slider(page, "gap_degrees", "Gap between screens", 0, 15, lambda v: f"{v:.1f}\u00b0")
        self._slider(page, "prediction_ms", "Motion prediction", 0, 60, lambda v: f"{v:.0f} ms",
                     "Raise it if screens trail your head. Lower it if they jitter.")
        self._slider(page, "vertical_fov", "Lens angle", 18, 30, lambda v: f"{v:.1f}\u00b0")
        self.auto_fov = tk.BooleanVar()
        ttk.Checkbutton(page, text="Automatic lens angle", variable=self.auto_fov,
                        command=self._auto_changed).pack(anchor="w", pady=(self.px(6), 0))

    def _shortcuts_page(self, page):
        self._label(page, "Click a shortcut, then press the new keys.", 9, SOFT).pack(fill="x", pady=(0, self.px(6)))
        self.key_buttons = {}
        for action, name in ACTION_NAMES.items():
            row = tk.Frame(page, bg=CARD)
            row.pack(fill="x", pady=self.px(3))
            self._label(row, name, wraplength=self.px(190)).pack(side="left")
            button = self._button(row, "", lambda a=action: self.change_shortcut(a))
            button.configure(width=20)
            button.pack(side="right")
            self.key_buttons[action] = button
        row = tk.Frame(page, bg=CARD)
        row.pack(fill="x", pady=(self.px(10), 0))
        self._label(row, "Move the window in use").pack(side="left")
        self.move_box = ttk.Combobox(row, values=[k or "Off" for k in main.MOVE_KEYS], state="readonly", width=16)
        self.move_box.pack(side="right")
        self.move_box.bind("<<ComboboxSelected>>", self._move_changed)
        self.move_box.bind("<MouseWheel>", lambda event: "break")
        self._label(page, "Hold these keys and press 1 to 6 to send a window to that screen, "
                          "or 0 to send it back to your main screen.", 9, SOFT, wraplength=self.px(365)).pack(fill="x")
        self.key_note = self._label(page, "", 9, AMBER, wraplength=self.px(365), height=3)
        self.key_note.configure(anchor="nw")
        self.key_note.pack(fill="x", pady=(self.px(8), 0))

    def _options_page(self, page):
        self.switches = {}
        for key, name, note in (
                ("drift_correction", "Correct slow sideways drift",
                 "While your head rests on a screen, that screen is eased back to the center."),
                ("auto_start", "Start when the glasses are plugged in",
                 "Closing this window then keeps the app beside the clock, waiting. "
                 "To quit, right-click its icon there.")):
            self.switches[key] = tk.BooleanVar()
            ttk.Checkbutton(page, text=name, variable=self.switches[key],
                            command=lambda k=key: self._switch_changed(k)).pack(anchor="w", pady=(self.px(4), 0))
            self._label(page, note, 9, SOFT, wraplength=self.px(345)).pack(
                fill="x", padx=(self.px(23), 0), pady=(0, self.px(10)))
        self._button(page, "Reset everything to defaults", self.reset).pack(anchor="w", pady=(self.px(6), 0))

    def _choice(self, card, name, values, width=12):
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", pady=self.px(3))
        self._label(row, name).pack(side="left")
        box = ttk.Combobox(row, values=values, state="readonly", width=width)
        box.pack(side="right")
        box.bind("<<ComboboxSelected>>", lambda event: self._choice_changed(event.widget))
        box.bind("<MouseWheel>", lambda event: "break")
        return box

    def _slider(self, card, key, name, low, high, show, note=""):
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", pady=(self.px(4), 0))
        self._label(row, name).pack(side="left")
        value = self._label(row, "", color=SOFT)
        value.pack(side="right")
        slider = ttk.Scale(card, from_=low, to=high, command=lambda v: self._slider_changed(key, float(v)))
        slider.pack(fill="x", pady=(self.px(2), 0))
        if note:
            self._label(card, note, 9, SOFT).pack(fill="x")
        self.sliders[key] = slider, value, show

    def _show_slider(self, key, number):
        """Move a slider without treating it as a change made by the user."""
        slider, value, show = self.sliders[key]
        command = slider.cget("command")
        slider.configure(command="")
        slider.set(number)
        slider.configure(command=command)
        value.configure(text=show(number))

    # --------------------------------------------------------------- settings

    def _show_settings(self):
        """Bring every control in line with self.config."""
        config = self.config
        self.choices["screens"].set(config["screens"])
        self.choices["columns"].set(config["columns"])
        sizes = set(main.screen_sizes(config))
        self.choices["size"].set(size_name(sizes.pop()) if len(sizes) == 1 else "Mixed")
        self.choices["size"].configure(values=list(SIZES))
        for key in self.sliders:
            self._show_slider(key, config[key] or (23.5 if key == "vertical_fov" else 0))
        self.auto_fov.set(not config["vertical_fov"])
        self._auto_changed(save=False)
        for key, variable in self.switches.items():
            variable.set(bool(config[key]))
        for action, button in self.key_buttons.items():
            button.configure(text=config["shortcuts"][action])
        self.move_box.set(config["move_keys"] or "Off")
        self._show_setup()
        self._draw_picture()

    def _changed(self):
        self._show_setup()
        self._save_soon()

    def _choice_changed(self, box):
        box.selection_clear()
        if box is self.choices["size"]:
            self.config["width"], self.config["height"] = SIZES[box.get()]
            self.config["sizes"] = []
        self.config["screens"] = int(self.choices["screens"].get())
        self.config["columns"] = int(self.choices["columns"].get())
        self._show_settings()
        self._save_soon()

    def set_screen_size(self, number, size):
        sizes = [list(size) for size in main.screen_sizes(self.config)]
        sizes[number] = list(size)
        # Sizes equal to the common one are left open, so they follow it later.
        common = [self.config["width"], self.config["height"]]
        self.config["sizes"] = [None if size == common else size for size in sizes]
        if not any(self.config["sizes"]):
            self.config["sizes"] = []
        self._show_settings()
        self._save_soon()

    def _screen_menu(self, event, number):
        if self.state != "idle":
            return
        menu = tk.Menu(self.root, tearoff=0, bg=FIELD, fg=TEXT, activebackground=BLUE, activeforeground="#ffffff",
                       font=("Segoe UI", 10), relief="flat")
        now = main.screen_sizes(self.config)[number]
        for name, size in SIZES.items():
            menu.add_command(label=("\u2713 " if size == now else "    ") + name,
                             command=lambda s=size: self.set_screen_size(number, s))
        menu.tk_popup(event.x_root, event.y_root)

    def _slider_changed(self, key, number):
        number = round(number, 0 if key == "prediction_ms" else 2)
        self.config[key] = number
        self.sliders[key][1].configure(text=self.sliders[key][2](number))
        self._send(key)
        self._changed()

    def _send(self, key):
        if self.state == "running":
            self.engine.send(f"set {key} {self.config[key]}")

    def _auto_changed(self, save=True):
        slider, value, show = self.sliders["vertical_fov"]
        automatic = self.auto_fov.get()
        slider.state(["disabled" if automatic else "!disabled"])
        number = 0 if automatic else round(float(slider.get()), 2)
        value.configure(text="Automatic" if automatic else show(number))
        if save:
            self.config["vertical_fov"] = number
            self._send("vertical_fov")
            self._changed()

    def _switch_changed(self, key):
        self.config[key] = int(self.switches[key].get())
        self._send(key) if key in main.LIVE else None
        self._save_soon()

    def reset(self):
        if self.state != "idle" or not messagebox.askyesno(
                appinfo.NAME, "Put all settings and shortcuts back to how they came?\nSaved setups are kept."):
            return
        self.config = copy.deepcopy(main.DEFAULTS)
        self._show_settings()
        self.save()

    # ---------------------------------------------------------------- setups

    @staticmethod
    def _setups_file():
        return os.path.join(os.path.dirname(main.CONFIG), "setups.json")

    def _load_setups(self):
        try:
            with open(self._setups_file(), encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                return {str(name): self._clean_setup(setup) for name, setup in saved.items()
                        if isinstance(setup, dict)}
        except (OSError, ValueError):
            pass
        return {name: self._clean_setup(setup) for name, setup in STARTERS.items()}

    @staticmethod
    def _clean_setup(setup):
        """Only known settings, within their limits; defaults for the rest."""
        clean = {key: copy.deepcopy(main.DEFAULTS[key]) for key in SETUP_KEYS}
        for key in SETUP_KEYS:
            value = setup.get(key)
            if key == "sizes":
                if isinstance(value, list):
                    clean[key] = [main.clean_size(size) for size in value[:6]]
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                low, high = main.LIMITS[key]
                value = max(low, min(high, value))
                clean[key] = int(value) if key in main.WHOLE else value
        return clean

    def _same(self, setup):
        plain = [key for key in SETUP_KEYS if key not in ("width", "height", "sizes")]
        return (all(abs(self.config[key] - setup[key]) < 0.005 for key in plain)
                and main.screen_sizes(self.config) == main.screen_sizes(setup))

    def _show_setup(self):
        name = next((name for name, setup in self.setups.items() if self._same(setup)), None)
        self.setup_box.configure(values=list(self.setups))
        self.setup_box.set(name or "Custom")
        self._enable(self.delete_button, name is not None)

    def _store_setups(self):
        path = self._setups_file()
        try:
            with open(path + ".new", "w", encoding="utf-8") as f:
                json.dump(self.setups, f, indent=2, ensure_ascii=False)
            os.replace(path + ".new", path)
        except OSError as error:
            self.status.configure(text=f"The setup could not be saved: {error.strerror}", fg=RED)
        self._show_setup()

    def use_setup(self, name):
        setup = self.setups.get(name)
        if setup is None:
            return
        before = main.screen_sizes(self.config), [self.config[k] for k in ("columns", "refresh")]
        self.config.update(copy.deepcopy(setup))
        after = main.screen_sizes(self.config), [self.config[k] for k in ("columns", "refresh")]
        self._show_settings()
        self.setup_box.selection_clear()
        self.save()
        if self.state == "running":
            if before != after:
                self._restart = self.previewing
                self.stop()
                self.status.configure(text=f"Switching to {name}...", fg=SOFT)
            else:
                for key in main.LIVE:
                    self._send(key)

    def save_setup(self):
        name = simpledialog.askstring(appinfo.NAME, "Name for this setup:", parent=self.root)
        name = (name or "").strip()[:40]
        if not name:
            return
        if name in self.setups and not messagebox.askyesno(appinfo.NAME, f"Replace the setup \u201c{name}\u201d?"):
            return
        self.add_setup(name)

    def add_setup(self, name):
        self.setups.pop(name, None)
        # First in the list, so it is the one shown if an older setup is identical.
        self.setups = {name: {key: copy.deepcopy(self.config[key]) for key in SETUP_KEYS}, **self.setups}
        self._store_setups()

    def delete_setup(self):
        name = self.setup_box.get()
        if name in self.setups and messagebox.askyesno(appinfo.NAME, f"Delete the setup \u201c{name}\u201d?"):
            del self.setups[name]
            self._store_setups()

    # ------------------------------------------------------------- shortcuts

    def change_shortcut(self, action):
        if self.state != "idle":
            return
        self._show_settings()
        self.key_buttons[action].configure(text="Press keys...")
        self.key_note.configure(text="Use at least two of Ctrl, Alt, Shift and Win, plus one more key. "
                                     "Press Esc to cancel.", fg=SOFT)

        def pressed(event):
            if event.keycode in (0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5):
                return "break"      # still holding down modifiers
            if event.keycode == 0x1B:
                self._end_capture("")
            elif event.keycode in shortcuts.NAMES:
                self.set_shortcut(action, shortcuts.text_of(shortcuts.pressed_modifiers(), event.keycode))
            return "break"

        self.root.bind_all("<KeyPress>", pressed)
        self.root.focus_force()

    def _end_capture(self, note, color=AMBER):
        self.root.unbind_all("<KeyPress>")
        self.key_note.configure(text=note, fg=color)
        self._show_settings()

    def set_shortcut(self, action, text):
        try:
            shortcuts.parse(text)
        except ValueError:
            self._end_capture(f"{text} was not used. A shortcut needs at least two of Ctrl, Alt, Shift and Win.")
            return
        taken = {keys: name for _, keys, name in
                 ((0, shortcuts.text_of(m, k), name) for m, k, name in main.hotkeys({**self.config, "screens": 6}))
                 if name != action}
        if text in taken:
            other = taken[text]
            self._end_capture(f"{text} is already used here for: {ACTION_NAMES.get(other, 'moving windows')}.")
        elif text != self.config["shortcuts"][action] and not shortcuts.is_free(text):
            self._end_capture(f"{text} is already used by another program.")
        else:
            self.config["shortcuts"][action] = text
            self._end_capture(f"Saved: {text}", GREEN)
            self._save_soon()

    def _move_changed(self, event):
        self.move_box.selection_clear()
        keys = self.move_box.get().replace("Off", "")
        numbers = {f"{keys}+{n}" for n in range(7)}
        if keys and numbers & set(self.config["shortcuts"].values()):
            self._end_capture("One of your other shortcuts already uses those keys with a number.")
            return
        self.config["move_keys"] = keys
        self._end_capture("")
        self._save_soon()

    # ----------------------------------------------------------------- saving

    def _save_soon(self):
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(400, self.save)

    def save(self):
        if self._save_job:
            self.root.after_cancel(self._save_job)
            self._save_job = None
        try:
            main.save_config(self.config)
        except OSError as error:
            self.status.configure(text=f"Settings could not be saved: {error.strerror}", fg=RED)

    def _draw_picture(self):
        """The arrangement, drawn from the same numbers the glasses use."""
        c = self.picture
        c.delete("all")
        sizes = main.screen_sizes(self.config)
        rows = displays.split_rows(len(sizes), min(self.config["columns"], len(sizes)))
        gap, margin = 60, self.px(12)       # gap in screen pixels, margin in window pixels
        wide = max(sum(sizes[i][0] for i in row) + gap * (len(row) - 1) for row in rows)
        tall = [max(sizes[i][1] for i in row) for row in rows]
        high = sum(tall) + gap * (len(rows) - 1)
        width, height = int(c["width"]), int(c["height"])
        unit = min((width - 2 * margin) / wide, (height - 2 * margin) / high, height * 0.6 / 1080)
        y = (height - high * unit) / 2
        for row, row_height in zip(rows, tall):
            x = (width - (sum(sizes[i][0] for i in row) + gap * (len(row) - 1)) * unit) / 2
            for i in row:
                w, h = sizes[i][0] * unit, sizes[i][1] * unit
                top = y + (row_height * unit - h) / 2
                tag = f"screen{i}"
                c.create_rectangle(x, top, x + w, top + h, fill=FIELD, outline=BLUE, activefill=LINE, tags=tag)
                c.create_text(x + w / 2, top + h / 2, text=str(i + 1), fill=TEXT, font=("Segoe UI", 10),
                              state="disabled")
                c.tag_bind(tag, "<Button-1>", lambda event, n=i: self._screen_menu(event, n))
                x += w + gap * unit
            y += (row_height + gap) * unit

    # ---------------------------------------------------------------- running

    def start(self, preview=False):
        if self.state == "running" or self.state == "starting":
            self.stop()
            return
        if self.state != "idle":
            return
        self.save()
        self.last_line = self._reason = ""
        self.previewing = preview
        self.shown = self.config["screens"]
        try:
            self.engine = Engine(self.messages, ["--preview"] if preview else [])
        except OSError as error:
            self.status.configure(text=f"Could not start: {error}", fg=RED)
            return
        self.state = "starting"
        self.status.configure(text=f"Adding {self.config['screens']} screens. Yours may flicker for "
                                   f"about {3 * self.config['screens'] + 2} seconds.", fg=SOFT)
        self.refresh()

    def stop(self):
        if self.engine and self.state in ("starting", "running"):
            self.state = "stopping"
            self.engine.send("quit")
            self.status.configure(text="Putting your screens back...", fg=SOFT)
            self.refresh()

    def close(self):
        """The window's X: hide while waiting for the glasses, otherwise quit."""
        if self.config["auto_start"]:
            self.root.withdraw()
            if not self._hidden_before:
                self._hidden_before = True
                self.tray.notice("Still here beside the clock. Right-click the icon to quit.")
        else:
            self.quit()

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _destroy(self):
        self._stop_looking.set()
        self.tray.close()
        self.root.destroy()

    def quit(self):
        self.closing = True
        self._restart = None
        if self._save_job:
            self.save()
        if self.state == "idle":
            self._destroy()
        else:
            self.stop()

    def _tray(self, action):
        if action == "open":
            self.show()
        elif action == "quit":
            self.quit()
            return self.state == "idle"
        elif action == "recenter" and self.engine:
            self.engine.send("recenter")
        elif action == "toggle" and (self.state != "idle" or self.tray.can_start):
            self.start()
        return False

    def _glasses_came_or_went(self):
        """Called after every ready check, about every 2 seconds."""
        ready = all(level == "good" for level, _ in self.found.values())
        gone = self.found["screen"][1].startswith("Not")
        self._good = self._good + 1 if ready else 0
        self._gone = self._gone + 1 if gone else 0
        if self.state == "running" and not self.previewing and self._gone >= 2:
            self._reason = "The glasses were unplugged. Your screens are back to normal."
            self._armed = True
            self.stop()
        elif self.state == "idle" and not self.closing:
            if self._gone >= 2:
                self._armed = True
            elif self._armed and self._good >= 2:
                self._armed = False
                if self.config["auto_start"]:
                    self.start()

    def _pump(self):
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "found":
                    self.found = value
                    self.refresh()
                    self._glasses_came_or_went()
                elif kind == "tray":
                    if self._tray(value):
                        return
                elif kind == "line":
                    self._line(value)
                elif self._ended(value):
                    return
        except queue.Empty:
            pass
        self.root.after(50, self._pump)

    def _line(self, line):
        if line == "@running":
            if self.state == "starting":
                self.state = "running"
                self.status.configure(text="Running", fg=GREEN)
                for key in main.LIVE:       # anything moved while it was starting
                    self.engine.send(f"set {key} {self.config[key]}")
                self.refresh()
        elif line.startswith("@distance "):
            self.config["distance"] = round(float(line.split()[1]), 3)
            self._show_slider("distance", self.config["distance"])
            self._changed()
        elif line.startswith("@screens "):
            self.shown = int(line.split()[1])
        elif line.startswith("@follow "):
            self.live_buttons["follow"].configure(text=f"Follow head: {'on' if line.endswith('1') else 'off'}")
        elif line.strip():
            self.last_line = line.strip()
            self.log.configure(state="normal")
            self.log.insert("end", line + "\n")
            if int(self.log.index("end-1c").split(".")[0]) > 500:
                self.log.delete("1.0", "100.0")
            self.log.see("end")
            self.log.configure(state="disabled")
            speed = re.match(r"\s*([\d.]+) frames/s, \d+ late \| (.*)", line)
            if speed and self.state == "running":
                self.status.configure(text=f"Running at {float(speed[1]):.0f} frames per second\n" + (
                    f"This PC allows only {self.shown} screens right now." if self.shown < self.config["screens"]
                    else speed[2]), fg=AMBER if self.shown < self.config["screens"] else GREEN)

    def _ended(self, code):
        self.engine, self.state = None, "idle"
        self.live_buttons["follow"].configure(text="Follow head: off")
        if self.closing:
            self._destroy()
            return True
        if self._restart is not None and not code:
            preview, self._restart = self._restart, None
            self.start(preview)
            return False
        self._restart = None
        if self._reason and not code:
            self.status.configure(text=self._reason, fg=SOFT)
        elif code:
            self.status.configure(text=self.last_line or f"It stopped unexpectedly (code {code}).", fg=RED)
        else:
            self.status.configure(text="Stopped. Your screens are back to normal.", fg=SOFT)
        self.refresh()
        return False

    # ------------------------------------------------------------- ready check

    def _look_loop(self):
        while not self._stop_looking.is_set():
            try:
                self.messages.put(("found", look()))
            except Exception as error:      # keep checking; the next look may work
                self.messages.put(("line", f"Ready check: {error}"))
            self._stop_looking.wait(2)

    def refresh(self):
        found, idle = self.found, self.state == "idle"
        for key, (level, text) in found.items():
            dot, label = self.lights[key]
            dot.configure(fg=GREEN if level == "good" else RED)
            label.configure(text=text)
        good = {key: level == "good" for key, (level, _) in found.items()}
        if not found or not idle:
            advice = ""
        elif not good["driver"]:
            advice = "Install the free Parsec Virtual Display Driver. This app needs it to create the screens."
        elif not good["screen"] and "main" in found["screen"][1]:
            advice = "In Windows display settings, make your computer's own screen the main display."
        elif not good["screen"]:
            advice = "Plug the glasses into a USB-C port that supports video, press Windows+P and choose Extend."
        elif not good["sensor"]:
            advice = "The picture works but the motion sensor was not found. Unplug the glasses and plug them in again."
        else:
            advice = ""
        self.advice.configure(text=advice or ("Everything is ready." if found and idle else ""),
                              fg=AMBER if advice else GREEN)
        if found and not good["driver"]:
            self.driver_button.pack(fill="x", pady=(self.px(6), 0))
        else:
            self.driver_button.pack_forget()

        ready = bool(found) and all(good.values())
        if idle:
            self.start_button.configure(text="Start", style="Main.TButton")
            self._enable(self.start_button, ready)
        else:
            self.start_button.configure(text="Stop" if self.state != "stopping" else "Stopping...",
                                        style="Stop.TButton")
            self._enable(self.start_button, self.state != "stopping")
        self._enable(self.preview_button, idle and good.get("driver", False))
        for button in self.live_buttons.values():
            self._enable(button, self.state == "running")
        for box in (*self.choices.values(), self.move_box):
            box.configure(state="readonly" if idle else "disabled")
        for button in self.key_buttons.values():
            self._enable(button, idle)
        self.setup_box.configure(state="readonly" if self.state in ("idle", "running") else "disabled")
        self.tray.running, self.tray.can_start = not idle, ready

    @staticmethod
    def _enable(widget, on):
        widget.state(["!disabled" if on else "disabled"])

    # ------------------------------------------------------------------ extras

    def toggle_log(self):
        if self.log_window.state() != "withdrawn":
            self.log_window.withdraw()
            self.log_button.configure(text="Show messages")
        else:
            self.log_window.deiconify()
            self.log_button.configure(text="Hide messages")

    def help(self):
        window = tk.Toplevel(self.root, bg=CARD, padx=self.px(22), pady=self.px(18))
        window.title(f"{appinfo.NAME} help")
        window.transient(self.root)
        window.resizable(False, False)
        self._label(window, "Getting started", 12, bold=True).pack(fill="x")
        for text in ("1. Plug in the glasses, press Windows+P and choose Extend.",
                     "2. Lay the glasses flat and still for 3 seconds, so the sensor can settle.",
                     "3. Press Start, put the glasses on and look straight ahead.",
                     "4. Move the mouse up from your computer's screen to reach the new screens.",
                     f"If you only see black, press {self.config['shortcuts']['recenter']} to bring the screens to you."):
            self._label(window, text, wraplength=self.px(440)).pack(fill="x", pady=self.px(2))
        self._label(window, "Shortcuts", 12, bold=True).pack(fill="x", pady=(self.px(14), self.px(2)))
        table = tk.Frame(window, bg=CARD)
        table.pack(fill="x")
        lines = [(self.config["shortcuts"][action], what) for action, what in ACTION_NAMES.items()]
        if self.config["move_keys"]:
            lines.append((self.config["move_keys"] + "+1 to 6", "Send the window in use to that screen"))
            lines.append((self.config["move_keys"] + "+0", "Send it back to your main screen"))
        for row, (keys, what) in enumerate(lines):
            self._label(table, keys, color=BLUE).grid(row=row, column=0, sticky="w", padx=(0, self.px(18)))
            self._label(table, what).grid(row=row, column=1, sticky="w")
        self._label(window, f"Version {appinfo.VERSION}. Free and open source (MIT). Not made by or connected "
                            "with XREAL or Parsec.", 9, SOFT, wraplength=self.px(440)).pack(
            fill="x", pady=(self.px(16), self.px(10)))
        row = tk.Frame(window, bg=CARD)
        row.pack(fill="x")
        if appinfo.PROJECT_URL:
            self._button(row, "Project page", lambda: webbrowser.open(appinfo.PROJECT_URL)).pack(side="left")
        self._button(row, "Close", window.destroy).pack(side="right")
        window.bind("<Escape>", lambda event: window.destroy())
        window.focus_set()
        return window


def run():
    user32 = main.user32
    user32.SetProcessDpiAwarenessContext(C.c_void_p(-2))        # sharp text at the laptop's scaling
    C.windll.shell32.SetCurrentProcessExplicitAppUserModelID(C.c_wchar_p("OpenVisorDesk.Control"))
    tracking.k32.CreateMutexW(None, False, "Local\\OpenVisorDeskControl")
    if C.get_last_error() == 183:
        tray.show_running_copy()
        return
    App().root.mainloop()


if __name__ == "__main__":
    try:
        run()
    except Exception as error:      # there is no console to show it in
        C.windll.user32.MessageBoxW(None, f"{type(error).__name__}: {error}", appinfo.NAME, 0x10)
        raise
