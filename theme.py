"""Visual language: a pad bank. Warm graphite chassis, bone labels, and one colour per pad.

Pads are dim when idle and fully lit while they play; colour is how you find a sound fast.
Everything that isn't a pad stays quiet.
"""
import tkinter.font as tkfont

# chassis
CHASSIS = "#34312D"   # window background
PANEL = "#403C37"     # raised panels (settings, dialogs)
WELL = "#2A2825"      # recessed areas (waveform, inputs)
EDGE = "#524D46"      # control fills, hairlines
BONE = "#EDE6DA"      # primary text
DUST = "#A79E90"      # secondary text
INK = "#1E1C1A"       # text on lit pads / primary buttons
AMBER = "#F2A541"     # primary action
AMBER_HI = "#F6B964"
CORAL = "#E5484D"     # stop / destructive
TEAL = "#2DD4BF"      # the ethmai.com logo's colour, used only for the footer mark on hover

PAD_COLORS = [
    ("Coral", "#E5484D"),
    ("Amber", "#F2A541"),
    ("Citron", "#C9D45C"),
    ("Mint", "#5FC7A0"),
    ("Cyan", "#3FA7D6"),
    ("Periwinkle", "#7B8CDE"),
    ("Orchid", "#C67BD6"),
    ("Rose", "#E8738F"),
]


def pad_color(i):
    return PAD_COLORS[int(i) % len(PAD_COLORS)][1]


def mix(a, b, t):
    """Blend colour a toward b by t (0..1)."""
    a = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


def unlit(color):
    return mix(PANEL, color, 0.20)


def hover(color):
    return mix(PANEL, color, 0.32)


_family = None


def family(kind="regular"):
    """Bahnschrift (ships with Windows 10+) with a Segoe UI fallback."""
    global _family
    if _family is None:
        fams = set(tkfont.families())
        _family = "bahn" if "Bahnschrift" in fams else "segoe"
    if _family == "bahn":
        return {
            "regular": "Bahnschrift",
            "light": "Bahnschrift Light",
            "semibold": "Bahnschrift SemiBold",
            "pad": "Bahnschrift SemiBold SemiConden",
            "cond": "Bahnschrift SemiCondensed",
        }[kind]
    return {"regular": "Segoe UI", "light": "Segoe UI Light", "semibold": "Segoe UI Semibold",
            "pad": "Segoe UI Semibold", "cond": "Segoe UI"}[kind]


def font(size, kind="regular"):
    return (family(kind), size)


def slider(parent, variable, command, bg=PANEL, to=1.5):
    """Flat level slider: amber knob on a recessed track."""
    import tkinter as tk
    return tk.Scale(parent, from_=0, to=to, resolution=0.01, orient="horizontal", variable=variable,
                    command=command, showvalue=False, bg=AMBER, activebackground=AMBER_HI, troughcolor=WELL,
                    bd=0, highlightthickness=0, sliderrelief="flat", width=8, sliderlength=16)


def round_rect(cv, x0, y0, x1, y1, r, **kw):
    """Rounded rectangle on a Tk canvas (smoothed polygon)."""
    r = max(0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
           x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, splinesteps=12, **kw)


def style_ttk(root):
    from tkinter import ttk
    s = ttk.Style(root)
    s.theme_use("clam")
    base = font(10)
    s.configure(".", background=CHASSIS, foreground=BONE, fieldbackground=WELL, font=base,
                bordercolor=EDGE, lightcolor=EDGE, darkcolor=EDGE, troughcolor=WELL,
                selectbackground=EDGE, selectforeground=BONE, focuscolor=AMBER)
    s.configure("TFrame", background=CHASSIS)
    s.configure("Panel.TFrame", background=PANEL)
    s.configure("TLabel", background=CHASSIS, foreground=BONE)
    s.configure("Panel.TLabel", background=PANEL, foreground=BONE)
    s.configure("Muted.TLabel", background=PANEL, foreground=DUST, font=font(9))
    s.configure("Head.TLabel", background=PANEL, foreground=BONE, font=font(12, "semibold"))
    s.configure("Status.TLabel", background=CHASSIS, foreground=DUST, font=font(9))

    s.configure("TButton", background=EDGE, foreground=BONE, borderwidth=0, padding=(14, 7),
                font=font(10), focusthickness=1)
    s.map("TButton", background=[("pressed", mix(EDGE, BONE, 0.08)), ("active", mix(EDGE, BONE, 0.12))])
    s.configure("Primary.TButton", background=AMBER, foreground=INK, font=font(10, "semibold"))
    s.map("Primary.TButton", background=[("pressed", mix(AMBER, INK, 0.1)), ("active", AMBER_HI)])
    s.configure("Stop.TButton", background=mix(CHASSIS, CORAL, 0.55), foreground=BONE, font=font(10, "semibold"))
    s.map("Stop.TButton", background=[("active", mix(CHASSIS, CORAL, 0.75))])
    s.configure("Quiet.TButton", background=CHASSIS, foreground=DUST, padding=(8, 7))
    s.map("Quiet.TButton", background=[("active", PANEL)], foreground=[("active", BONE)])
    s.configure("Accent.TButton", background=AMBER, foreground=INK, font=font(10, "semibold"))
    s.map("Accent.TButton", background=[("active", AMBER_HI)])

    s.configure("TCheckbutton", background=PANEL, foreground=BONE, indicatorbackground=WELL,
                indicatorforeground=AMBER)
    s.map("TCheckbutton", background=[("active", PANEL)], indicatorbackground=[("selected", WELL)])
    s.configure("Panel.TCheckbutton", background=PANEL, foreground=BONE, indicatorbackground=WELL,
                indicatorforeground=AMBER)
    s.map("Panel.TCheckbutton", background=[("active", PANEL)])

    s.configure("TCombobox", fieldbackground=WELL, background=EDGE, foreground=BONE, arrowcolor=BONE,
                selectbackground=WELL, selectforeground=BONE, padding=5)
    s.map("TCombobox", fieldbackground=[("readonly", WELL)], selectbackground=[("readonly", WELL)])
    for sty in ("TEntry", "TSpinbox"):
        s.configure(sty, fieldbackground=WELL, foreground=BONE, insertcolor=BONE, bordercolor=EDGE,
                    lightcolor=WELL, darkcolor=WELL, arrowcolor=BONE, background=EDGE, padding=4)
    s.map("TEntry", fieldbackground=[("readonly", WELL)], foreground=[("readonly", DUST)])
    s.configure("Horizontal.TScale", background=AMBER, troughcolor=WELL, bordercolor=PANEL,
                lightcolor=AMBER, darkcolor=AMBER, sliderlength=16)
    for sty in ("Horizontal.TScrollbar", "Vertical.TScrollbar"):
        s.configure(sty, background=EDGE, troughcolor=CHASSIS, bordercolor=CHASSIS, arrowcolor=DUST,
                    lightcolor=EDGE, darkcolor=EDGE, gripcount=0)
        # clam paints a scrollbar with nothing to scroll in light grey; keep it on the chassis
        s.map(sty, background=[("disabled", CHASSIS), ("active", mix(EDGE, BONE, 0.15))],
              troughcolor=[("disabled", CHASSIS)], lightcolor=[("disabled", CHASSIS)],
              darkcolor=[("disabled", CHASSIS)], bordercolor=[("disabled", CHASSIS)],
              arrowcolor=[("disabled", EDGE)])
    root.option_add("*TCombobox*Listbox.background", WELL)
    root.option_add("*TCombobox*Listbox.foreground", BONE)
    root.option_add("*TCombobox*Listbox.selectBackground", EDGE)
    root.option_add("*TCombobox*Listbox.font", font(10))
    root.option_add("*Menu.font", font(10))
    return s


def style_titlebar(win, color=CHASSIS):
    """Paint the Windows title bar to match the window instead of the default white.
    Windows 11 takes an exact caption colour; Windows 10 gets its dark title bar. Elsewhere it does nothing."""
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        dwm = ctypes.windll.dwmapi

        def put(attr, value):
            v = ctypes.c_int(value)
            return dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

        ref = lambda hx: int(hx[5:7] + hx[3:5] + hx[1:3], 16)  # COLORREF is 0x00BBGGRR
        if put(20, 1) != 0:  # DWMWA_USE_IMMERSIVE_DARK_MODE (19 on early Windows 10 builds)
            put(19, 1)
        put(35, ref(color))  # DWMWA_CAPTION_COLOR
        put(34, ref(color))  # DWMWA_BORDER_COLOR
        put(36, ref(BONE))   # DWMWA_TEXT_COLOR
    except Exception:
        pass


class SlimScrollbar:
    """A thin rounded scrollbar thumb drawn on a canvas, in place of ttk's boxy one. It widens and brightens
    under the pointer, pages on a click in the track, and drags like any scrollbar."""

    def __init__(self, parent, command, bg=CHASSIS, width=14):
        import tkinter as tk
        self.cv = tk.Canvas(parent, width=width, bg=bg, highlightthickness=0, bd=0)
        self.command = command
        self.lo, self.hi = 0.0, 1.0
        self.hot = self.dragging = False
        self._grab = None
        cv = self.cv
        cv.bind("<Configure>", lambda e: self._draw())
        cv.bind("<Enter>", lambda e: self._set_hot(True))
        cv.bind("<Leave>", lambda e: self._set_hot(False))
        cv.bind("<Button-1>", self._press)
        cv.bind("<B1-Motion>", self._drag)
        cv.bind("<ButtonRelease-1>", self._release)

    # geometry passthroughs so it can be packed like a widget
    def pack(self, **kw):
        self.cv.pack(**kw)

    def pack_forget(self):
        self.cv.pack_forget()

    def winfo_ismapped(self):
        return self.cv.winfo_ismapped()

    def set(self, lo, hi):
        self.lo, self.hi = float(lo), float(hi)
        self._draw()

    def _thumb(self):
        h = max(1, self.cv.winfo_height())
        span = max(28, (self.hi - self.lo) * h)  # keep a long list's thumb easy to grab
        top = self.lo / max(1e-6, 1 - (self.hi - self.lo)) * (h - span) if self.hi - self.lo < 1 else 0
        return top, top + span

    def _draw(self):
        cv = self.cv
        cv.delete("all")
        if self.hi - self.lo >= 1:
            return
        w = cv.winfo_width()
        y0, y1 = self._thumb()
        thick = 8 if (self.hot or self.dragging) else 4
        color = mix(EDGE, BONE, 0.32) if self.dragging else (mix(EDGE, BONE, 0.18) if self.hot else EDGE)
        x = w - 3 - thick / 2
        r = thick / 2
        cv.create_line(x, y0 + 2 + r, x, y1 - 2 - r, width=thick, fill=color, capstyle="round")

    def _set_hot(self, on):
        self.hot = on
        self._draw()

    def _press(self, e):
        y0, y1 = self._thumb()
        if y0 <= e.y <= y1:
            self.dragging, self._grab = True, (e.y, self.lo)
            self._draw()
        else:
            self.command("scroll", -1 if e.y < y0 else 1, "pages")

    def _drag(self, e):
        if not self.dragging:
            return
        h = max(1, self.cv.winfo_height())
        y_start, lo_start = self._grab
        y0, y1 = self._thumb()
        travel = max(1, h - (y1 - y0))
        frac = lo_start + (e.y - y_start) / travel * (1 - (self.hi - self.lo))
        self.command("moveto", max(0.0, min(1.0, frac)))

    def _release(self, e):
        self.dragging = False
        self._draw()
