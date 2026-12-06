"""Soundboard - play audio clips through your microphone.

Clips are mixed into an output device that feeds your mic (e.g. "SteelSeries Sonar -
Microphone" or VB-Audio "CABLE Input"), and optionally to a monitor device so you hear
them too. Optional mic passthrough mixes your real mic into the same output (needed for
VB-Cable setups; not needed with Sonar, which already mixes your headset mic in).
"""
import collections
import json
import math
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
import uuid

import numpy as np
import sounddevice as sd
import soundfile as sf
import tkinter as tk
from tkinter import ttk, filedialog, simpledialog, messagebox

try:
    import keyboard  # global hotkeys
except Exception:  # pragma: no cover
    keyboard = None

from remote import RemoteServer
from relay_client import RelayClient
from trimmer import TrimDialog
import media
import updater
from theme import (AMBER, BONE, CHASSIS, CORAL, DUST, EDGE, INK, PAD_COLORS, TEAL, WELL, SlimScrollbar, font,
                   hover as pad_hover, mix, pad_color, round_rect, style_titlebar, style_ttk, unlit)
import theme

try:
    import qrcode
except Exception:  # pragma: no cover
    qrcode = None

VERSION = "1.0.8"
FROZEN = getattr(sys, "frozen", False)  # running as the packaged Soundboard.exe
# bundled read-only files (icon) live next to the code; settings and sounds live in a
# per-user folder when packaged, so every person who installs it has their own board
RES_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
APP_DIR = (os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Soundboard")
           if FROZEN else os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
if FROZEN:
    # a windowed exe has nowhere to print errors; keep them in a log so problems can be reported
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        sys.stderr = sys.stdout = open(os.path.join(APP_DIR, "soundboard.log"), "w", encoding="utf-8", buffering=1)
    except OSError:
        pass
SOUNDS_DIR = os.path.join(APP_DIR, "sounds")
LONG_CLIP_SECONDS = 15  # longer files open in the trimmer right after adding
AUDIO_EXTS = (".wav", ".mp3", ".ogg", ".flac", ".aiff", ".aif", ".opus")
OFF = "(off)"

DEFAULT_CONFIG = {
    "mic_output": None,        # device name clips are sent to (feeds your mic)
    "monitor_output": None,    # device name you listen on
    "monitor_enabled": True,
    "passthrough_input": None, # real mic to mix into mic_output, or None
    "sound_volume": 0.8,
    "monitor_volume": 0.5,
    "passthrough_volume": 1.0,
    "allow_overlap": True,
    "stop_hotkey": "",
    "relay_enabled": True,     # phone remote through the cloud relay (no ports / IPs)
    "relay_paired": False,     # connect to the relay only once you've chosen to pair a phone
    "relay_url": "https://soundboard.ethmai.com",
    "check_updates": True,
    "relay_device": "",        # generated on first run
    "relay_secret": "",        # proves this PC owns relay_device; never shown
    "relay_phone_key": "",     # handed to phones when they pair
    "remote_enabled": False,   # advanced: also serve the remote directly on the LAN
    "remote_port": 80,         # falls back to 8765 if 80 is taken
    "remote_hostname": "",     # e.g. soundboard.example.com if you have a local DNS record
    "remote_key": "",          # secret in the remote link; generated on first run
    "clips": [],               # {id, name, path, hotkey, volume}
}


# --------------------------------------------------------------------------- devices
def _wasapi_index():
    for i, api in enumerate(sd.query_hostapis()):
        if "WASAPI" in api["name"]:
            return i
    return None


def list_devices(kind):
    """[(index, name)] for WASAPI devices of the given kind ('output' or 'input')."""
    api = _wasapi_index()
    key = "max_output_channels" if kind == "output" else "max_input_channels"
    return [
        (i, d["name"])
        for i, d in enumerate(sd.query_devices())
        if (api is None or d["hostapi"] == api) and d[key] > 0
    ]


def find_device(name, kind):
    if not name:
        return None
    for i, n in list_devices(kind):
        if n == name:
            return i
    return None


def default_device_name(kind):
    api = _wasapi_index()
    if api is None:
        return None
    idx = sd.query_hostapis(api)[f"default_{kind}_device"]
    return sd.query_devices(idx)["name"] if idx >= 0 else None


def default_input_name():
    return default_device_name("input")


def guess_mic_output():
    for _, name in list_devices("output"):
        if "Sonar - Microphone" in name or "CABLE Input" in name:
            return name
    return None


def _wasapi_settings():
    try:
        return sd.WasapiSettings(auto_convert=True)
    except Exception:
        return None


# --------------------------------------------------------------------------- audio
def load_audio(path, rate):
    data, sr = sf.read(path, dtype="float32", always_2d=True)
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    elif data.shape[1] > 2:
        data = data[:, :2]
    if sr != rate and len(data):
        n = max(1, int(round(len(data) * rate / sr)))
        x = np.linspace(0, len(data) - 1, n)
        xp = np.arange(len(data))
        data = np.stack([np.interp(x, xp, data[:, c]) for c in range(2)], axis=1)
    return np.ascontiguousarray(data, dtype=np.float32)


SAT_KNEE = 0.8  # boosted sounds pass through untouched below this level and saturate smoothly above it


def saturate(x):
    """Soft-clip in place: identity up to SAT_KNEE, then a tanh curve that approaches full scale without
    the harsh hard-clip crackle. Used only on sounds boosted past 100%, so they get genuinely louder."""
    a = np.abs(x)
    over = a > SAT_KNEE
    if over.any():
        room = 1.0 - SAT_KNEE
        x[over] = np.sign(x[over]) * (SAT_KNEE + room * np.tanh((a[over] - SAT_KNEE) / room))
    return x


class Voice:
    __slots__ = ("data", "pos", "gain", "clip_id", "stopped")

    def __init__(self, data, gain, clip_id):
        self.data, self.pos, self.gain, self.clip_id, self.stopped = data, 0, gain, clip_id, False


class Ring:
    """Small FIFO of stereo frames used for mic passthrough."""

    def __init__(self, max_frames):
        self.q, self.n, self.max = collections.deque(), 0, max_frames
        self.lock = threading.Lock()

    def write(self, x):
        with self.lock:
            self.q.append(x.copy())
            self.n += len(x)
            while self.n > self.max and self.q:  # drop oldest to cap latency
                self.n -= len(self.q.popleft())

    def read_add(self, out, gain):
        frames, i = len(out), 0
        with self.lock:
            while i < frames and self.q:
                a = self.q[0]
                k = min(frames - i, len(a))
                out[i:i + k] += a[:k] * gain
                i += k
                self.n -= k
                if k == len(a):
                    self.q.popleft()
                else:
                    self.q[0] = a[k:]


class Bus:
    """One output stream that mixes any number of voices."""

    def __init__(self):
        self.stream = None
        self.rate = 48000
        self.voices = []
        self.lock = threading.Lock()
        self.gain = 1.0
        self.ring = None
        self.ring_gain = 1.0

    def open(self, device):
        self.close()
        if device is None:
            return
        info = sd.query_devices(device)
        self.rate = int(info["default_samplerate"])
        self.stream = sd.OutputStream(
            device=device, samplerate=self.rate, channels=2, dtype="float32",
            latency="low", callback=self._callback, extra_settings=_wasapi_settings(),
        )
        self.stream.start()

    def close(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
        self.stream = None
        with self.lock:
            self.voices = []

    def add(self, voice):
        with self.lock:
            self.voices.append(voice)

    def stop(self, clip_id=None):
        with self.lock:
            for v in self.voices:
                if clip_id is None or v.clip_id == clip_id:
                    v.stopped = True

    def playing_ids(self):
        with self.lock:
            return {v.clip_id for v in self.voices if not v.stopped}

    def set_gain(self, clip_id, gain):
        with self.lock:
            for v in self.voices:
                if v.clip_id == clip_id:
                    v.gain = gain

    def progress(self):
        with self.lock:
            return {v.clip_id: v.pos / max(1, len(v.data)) for v in self.voices if not v.stopped}

    def _callback(self, out, frames, _time, _status):
        out.fill(0)
        with self.lock:
            alive = []
            for v in self.voices:
                if v.stopped:
                    continue
                n = min(frames, len(v.data) - v.pos)
                g = v.gain * self.gain
                chunk = v.data[v.pos:v.pos + n] * g
                if g > 1.0:  # boosted: saturate this sound on its own instead of clipping the whole mix
                    saturate(chunk)
                out[:n] += chunk
                v.pos += n
                if v.pos < len(v.data):
                    alive.append(v)
            self.voices = alive
        if self.ring is not None:
            self.ring.read_add(out, self.ring_gain)
        np.clip(out, -1.0, 1.0, out=out)


class Engine:
    def __init__(self):
        self.mic = Bus()
        self.monitor = Bus()
        self.monitor_enabled = True
        self.allow_overlap = True
        self.cache = {}
        self.cache_lock = threading.Lock()
        self.pass_stream = None

    def get(self, path, rate):
        key = (path, rate)
        with self.cache_lock:
            if key in self.cache:
                return self.cache[key]
        data = load_audio(path, rate)
        with self.cache_lock:
            self.cache[key] = data
        return data

    def preload(self, paths):
        for p in paths:
            for bus in (self.mic, self.monitor):
                if bus.stream is not None:
                    try:
                        self.get(p, bus.rate)
                    except Exception:
                        pass

    def forget(self, path):
        with self.cache_lock:
            for k in [k for k in self.cache if k[0] == path]:
                del self.cache[k]

    def play(self, clip_id, path, volume):
        if not self.allow_overlap:
            self.stop_all()
        else:
            self.stop(clip_id)  # retrigger restarts the clip
        buses = [self.mic] + ([self.monitor] if self.monitor_enabled else [])
        for bus in buses:
            if bus.stream is not None:
                bus.add(Voice(self.get(path, bus.rate), volume, clip_id))

    def stop(self, clip_id):
        self.mic.stop(clip_id)
        self.monitor.stop(clip_id)

    def set_gain(self, clip_id, gain):
        """Change a sound's volume while it plays (the volume window adjusts it live)."""
        self.mic.set_gain(clip_id, gain)
        self.monitor.set_gain(clip_id, gain)

    def stop_all(self):
        self.mic.stop()
        self.monitor.stop()

    def playing_ids(self):
        return self.mic.playing_ids() | self.monitor.playing_ids()

    def progress(self):
        out = self.monitor.progress()
        for k, v in self.mic.progress().items():
            out[k] = max(v, out.get(k, 0.0))
        return out

    def set_passthrough(self, device):
        if self.pass_stream is not None:
            try:
                self.pass_stream.stop()
                self.pass_stream.close()
            except Exception:
                pass
            self.pass_stream = None
        self.mic.ring = None
        if device is None or self.mic.stream is None:
            return
        ch = min(2, sd.query_devices(device)["max_input_channels"])
        ring = Ring(int(self.mic.rate * 0.1))

        def cb(indata, _frames, _time, _status):
            ring.write(indata if ch == 2 else np.repeat(indata, 2, axis=1))

        self.pass_stream = sd.InputStream(
            device=device, samplerate=self.mic.rate, channels=ch, dtype="float32",
            latency="low", callback=cb, extra_settings=_wasapi_settings(),
        )
        self.pass_stream.start()
        self.mic.ring = ring

    def shutdown(self):
        self.set_passthrough(None)
        self.mic.close()
        self.monitor.close()


# --------------------------------------------------------------------------- UI
BG, PANEL, FG, MUTED = CHASSIS, theme.PANEL, BONE, DUST
TILE, TILE_HOVER, ACCENT = EDGE, mix(EDGE, BONE, 0.12), AMBER
MINT = PAD_COLORS[3][1]
PAD_H = 104


class App:
    COLS = 4

    def __init__(self, root):
        self.root = root
        self.cfg = self.load_config()
        self.save_config()  # persist generated defaults (e.g. the remote key)
        self.engine = Engine()
        self.tiles = {}
        self.durs = {}
        self.extracting = False
        self.extract_queue = []
        self.capturing = False
        self.remote = None
        self.relay = None

        root.title("Soundboard")
        root.configure(bg=BG)
        root.geometry("880x620")
        root.minsize(600, 440)
        self._style()
        self._build()
        style_titlebar(root)
        # every dialog gets a matching title bar the first time it opens
        root.bind_class("Toplevel", "<Map>", self._style_toplevel, add="+")
        self.apply_devices(initial=True)
        self.render_clips()
        self.register_hotkeys()
        self.apply_remote()
        self.apply_relay()
        self._tick()
        root.after(400, self.first_run_prompts)
        if FROZEN and self.cfg.get("check_updates", True):
            root.after(3000, self.check_updates)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---- config
    def load_config(self):
        cfg = dict(DEFAULT_CONFIG)
        self.first_run = not os.path.exists(CONFIG_PATH)
        os.makedirs(APP_DIR, exist_ok=True)
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, encoding="utf-8") as f:
                    saved = json.load(f)
                # boards from before relay_paired existed were already using the relay
                saved.setdefault("relay_paired", True)
                cfg.update(saved)
            except Exception:
                pass
        if not cfg["mic_output"]:
            cfg["mic_output"] = guess_mic_output()
            # VB-Cable carries only what we send it, so your voice has to be mixed in too
            if cfg["mic_output"] and "CABLE Input" in cfg["mic_output"] and not cfg["passthrough_input"]:
                cfg["passthrough_input"] = default_input_name()
        if not cfg["monitor_output"]:
            cfg["monitor_output"] = default_device_name("output")
        if not cfg["remote_key"]:
            cfg["remote_key"] = secrets.token_urlsafe(9)
        for k in ("relay_device", "relay_secret", "relay_phone_key"):
            if not cfg[k]:
                cfg[k] = secrets.token_urlsafe(18)
        return cfg

    def save_config(self):
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, indent=2)
        os.replace(tmp, CONFIG_PATH)

    # ---- layout
    def _style(self):
        style_ttk(self.root)

    def _style_toplevel(self, e):
        w = e.widget
        if getattr(w, "_titlebar_done", False):
            return
        w._titlebar_done = True
        style_titlebar(w, w.cget("bg"))

    def _build(self):
        head = tk.Frame(self.root, bg=BG)
        head.pack(fill="x", padx=20, pady=(16, 0))
        tk.Label(head, text="Soundboard", bg=BG, fg=FG, font=font(18, "semibold")).pack(side="left")
        self.settings_btn = ttk.Button(head, text="Settings", style="Quiet.TButton", command=self.toggle_settings)
        self.settings_btn.pack(side="right")
        ttk.Button(head, text="Pair a phone", command=self.pair_dialog).pack(side="right", padx=(0, 6))
        self.update_btn = ttk.Button(head, style="Primary.TButton", command=self.start_update)
        self.update_info = None
        self.updating = False
        self.relay_lbl = tk.Label(head, text="", bg=BG, fg=MUTED, font=font(9))
        self.relay_lbl.pack(side="right", padx=(0, 12))

        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=20, pady=(12, 4))
        ttk.Button(bar, text="Add sounds", style="Primary.TButton", command=self.add_sounds).pack(side="left")
        ttk.Button(bar, text="Stop all", style="Stop.TButton", command=self.engine.stop_all).pack(
            side="left", padx=(8, 0))
        self.stop_hk_btn = ttk.Button(bar, style="Quiet.TButton", command=self.set_stop_hotkey)
        self.stop_hk_btn.pack(side="left", padx=(4, 0))
        self._build_search(bar)

        self.settings_win = tk.Toplevel(self.root, bg=PANEL)
        self.settings_win.withdraw()
        self.settings_win.title("Soundboard settings")
        self.settings_win.transient(self.root)
        self.settings_win.minsize(780, 0)
        self.settings_win.protocol("WM_DELETE_WINDOW", self.toggle_settings)
        self.settings = tk.Frame(self.settings_win, bg=PANEL, padx=24, pady=20)
        self.settings.pack(fill="both", expand=True)
        self._build_settings(self.settings)
        self.settings_visible = False

        # scrollable pad grid
        wrap = tk.Frame(self.root, bg=BG)
        wrap.pack(fill="both", expand=True, padx=14, pady=(6, 0))
        self.wrap = wrap
        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        sb = SlimScrollbar(wrap, command=self.canvas.yview, bg=BG)
        self.grid = tk.Frame(self.canvas, bg=BG)
        self.grid.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.grid_win = self.canvas.create_window((0, 0), window=self.grid, anchor="nw")
        self.canvas.bind("<Configure>", self._on_grid_resize)
        self.vbar = sb

        def yset(lo, hi):
            sb.set(lo, hi)
            need = float(lo) > 0.0 or float(hi) < 1.0
            if need and not sb.winfo_ismapped():
                sb.pack(side="right", fill="y", before=self.canvas)
            elif not need and sb.winfo_ismapped():
                sb.pack_forget()

        self.canvas.configure(yscrollcommand=yset)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)

        foot = tk.Frame(self.root, bg=BG)
        foot.pack(fill="x", padx=20, pady=(4, 8))
        self._build_logo(foot)
        self.status = ttk.Label(foot, style="Status.TLabel", anchor="w")
        self.status.pack(side="left", fill="x", expand=True)

    def _build_search(self, bar):
        """A recessed search field on the right of the toolbar. Typing filters the pads by name."""
        self.search_var = tk.StringVar()
        box = tk.Frame(bar, bg=WELL, highlightthickness=1, highlightbackground=WELL, highlightcolor=EDGE)
        box.pack(side="right")
        glass = tk.Canvas(box, width=30, height=30, bg=WELL, highlightthickness=0)
        glass.pack(side="left")
        ring = glass.create_oval(10, 9, 19, 18, outline=MUTED, width=1.6)
        handle = glass.create_line(18, 17, 22, 21, fill=MUTED, width=1.8, capstyle="round")
        e = tk.Entry(box, textvariable=self.search_var, bg=WELL, fg=FG, insertbackground=FG, relief="flat", bd=0,
                     font=font(10), width=20, highlightthickness=0, selectbackground=EDGE, selectforeground=FG)
        e.pack(side="left", fill="y", ipady=6)
        hint = tk.Label(box, text="Search sounds", bg=WELL, fg=MUTED, font=font(10), cursor="xterm")
        clear = tk.Label(box, text="×", bg=WELL, fg=MUTED, font=font(12), cursor="hand2", width=2)
        self.search_entry = e

        def sync(*_):
            q = self.search_var.get()
            if q:
                hint.place_forget()
                clear.pack(side="left")
            else:
                hint.place(in_=e, x=0, rely=0.5, anchor="w")
                clear.pack_forget()
            if getattr(self, "_search_job", None):
                self.root.after_cancel(self._search_job)
            self._search_job = self.root.after(90, self._apply_search)

        def reset(_=None):
            self.search_var.set("")
            self.root.focus_set()
            return "break"

        self.search_var.trace_add("write", sync)
        hint.bind("<Button-1>", lambda _: e.focus_set())
        clear.bind("<Button-1>", reset)
        clear.bind("<Enter>", lambda _: clear.configure(fg=FG))
        clear.bind("<Leave>", lambda _: clear.configure(fg=MUTED))
        e.bind("<Escape>", reset)
        def lens(col):
            glass.itemconfigure(ring, outline=col)
            glass.itemconfigure(handle, fill=col)
            box.configure(highlightbackground=EDGE if col == FG else WELL)

        e.bind("<FocusIn>", lambda _: lens(FG))
        e.bind("<FocusOut>", lambda _: lens(MUTED))
        self.root.bind("<Control-f>", lambda _: (e.focus_set(), e.select_range(0, "end"), "break")[-1])
        self._search_job = None
        sync()

    def _apply_search(self):
        self._search_job = None
        self.canvas.yview_moveto(0)
        self.render_clips()

    def _build_logo(self, foot):
        """The ethmai.com mark in the footer corner: quiet until hovered, and a link to the site."""
        big = self.root.winfo_fpixels("1i") / 96 >= 1.5
        size = 48 if big else 24
        try:
            self._logo = tk.PhotoImage(file=os.path.join(RES_DIR, "assets", f"logo-{size}.png"))
            self._logo_hot = tk.PhotoImage(file=os.path.join(RES_DIR, "assets", f"logo-{size}-hot.png"))
        except tk.TclError:
            return
        mark = tk.Label(foot, image=self._logo, bg=BG, cursor="hand2", bd=0)
        mark.pack(side="right", padx=(12, 0))
        mark.bind("<Enter>", lambda _: mark.configure(image=self._logo_hot))
        mark.bind("<Leave>", lambda _: mark.configure(image=self._logo))
        mark.bind("<Button-1>", lambda _: webbrowser.open("https://ethmai.com"))

    def _on_wheel(self, e):
        w = self.root.winfo_containing(e.x_root, e.y_root)
        if w is not None and str(w).startswith(str(self.wrap)):
            self.canvas.yview_scroll(int(-e.delta / 120), "units")

    def _on_grid_resize(self, e):
        self.canvas.itemconfigure(self.grid_win, width=e.width)
        cols = max(2, min(6, e.width // 190))
        if cols != self.COLS:
            self.COLS = cols
            self.render_clips()

    def _build_settings(self, f):
        outs = [n for _, n in list_devices("output")]
        ins = [OFF] + [n for _, n in list_devices("input")]
        f.columnconfigure(1, weight=1)
        r = [0]

        def head(text, first=False):
            ttk.Label(f, text=text, style="Head.TLabel").grid(row=r[0], column=0, columnspan=3, sticky="w",
                                                              pady=(0 if first else 16, 6))
            r[0] += 1

        def row(label, widget, extra=None):
            ttk.Label(f, text=label, style="Panel.TLabel").grid(row=r[0], column=0, sticky="w", pady=4,
                                                                padx=(0, 16))
            widget.grid(row=r[0], column=1, sticky="ew", pady=4)
            if extra is not None:
                extra.grid(row=r[0], column=2, sticky="w", padx=(12, 0))
            r[0] += 1

        def hint(text):
            ttk.Label(f, text=text, style="Muted.TLabel").grid(row=r[0], column=1, columnspan=2, sticky="w",
                                                               pady=(0, 4))
            r[0] += 1

        head("Audio", first=True)
        self.mic_var = tk.StringVar(value=self.cfg["mic_output"] or "")
        cb = ttk.Combobox(f, textvariable=self.mic_var, values=outs, state="readonly")
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_device_change())
        row("Send sounds to", cb)
        hint("The device your mic listens to, such as SteelSeries Sonar - Microphone or CABLE Input.")

        self.mon_var = tk.StringVar(value=self.cfg["monitor_output"] or "")
        self.mon_on = tk.BooleanVar(value=self.cfg["monitor_enabled"])
        cb = ttk.Combobox(f, textvariable=self.mon_var, values=outs, state="readonly")
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_device_change())
        chk = ttk.Checkbutton(f, text="Hear sounds", variable=self.mon_on, style="Panel.TCheckbutton",
                              command=self.on_device_change)
        row("Listen on", cb, chk)

        self.pass_var = tk.StringVar(value=self.cfg["passthrough_input"] or OFF)
        cb = ttk.Combobox(f, textvariable=self.pass_var, values=ins, state="readonly")
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_device_change())
        row("Mic passthrough", cb)
        hint("Only for VB-Cable setups. Sonar already mixes your headset mic in.")

        self.vol_vars = {}
        for key, label in (("sound_volume", "Sound level"), ("monitor_volume", "Listening level"),
                           ("passthrough_volume", "Passthrough level")):
            v = tk.DoubleVar(value=self.cfg[key])
            self.vol_vars[key] = v
            row(label, theme.slider(f, v, lambda _=None: self.on_volume()))

        self.overlap = tk.BooleanVar(value=self.cfg["allow_overlap"])
        row("", ttk.Checkbutton(f, text="Let sounds overlap", variable=self.overlap,
                                style="Panel.TCheckbutton", command=self.on_volume))
        hint("When off, starting a sound stops the others.")

        btns = tk.Frame(f, bg=PANEL)
        ttk.Button(btns, text="Open sounds folder", command=self.open_sounds_folder).pack(side="left")
        row("", btns)

        head("Updates")
        self.upd_auto = tk.BooleanVar(value=self.cfg.get("check_updates", True))
        btns = tk.Frame(f, bg=PANEL)
        self.check_btn = ttk.Button(btns, text="Check for updates", command=lambda: self.check_updates(manual=True))
        self.check_btn.pack(side="left")
        ttk.Checkbutton(btns, text="Check when Soundboard opens", variable=self.upd_auto, style="Panel.TCheckbutton",
                        command=self.on_update_toggle).pack(side="left", padx=12)
        row(f"Version {VERSION}", btns)
        self.upd_hint = tk.StringVar(value="Updates come from downloads.ethmai.com. Your sounds and settings stay.")
        ttk.Label(f, textvariable=self.upd_hint, style="Muted.TLabel").grid(row=r[0], column=1, columnspan=2,
                                                                          sticky="w", pady=(0, 4))
        r[0] += 1

        head("Local network remote")
        self.remote_on = tk.BooleanVar(value=self.cfg["remote_enabled"])
        self.remote_url = tk.StringVar()
        url = ttk.Entry(f, textvariable=self.remote_url, state="readonly")
        chk = ttk.Checkbutton(f, text="On", variable=self.remote_on, style="Panel.TCheckbutton",
                              command=self.on_remote_toggle)
        row("Link", url, chk)
        btns = tk.Frame(f, bg=PANEL)
        ttk.Button(btns, text="Copy link", command=self.copy_remote_url).pack(side="left")
        ttk.Button(btns, text="Make a new link", command=self.new_remote_key).pack(side="left", padx=8)
        row("", btns)
        hint("Serves the remote straight from this PC on your Wi-Fi. Pair a phone works without it.")
        self.host_var = tk.StringVar(value=self.cfg.get("remote_hostname", ""))
        host = ttk.Entry(f, textvariable=self.host_var)
        host.bind("<Return>", lambda e: self.on_hostname())
        host.bind("<FocusOut>", lambda e: self.on_hostname())
        row("Hostname", host)
        hint("Optional local DNS name for this PC. Leave blank to use its IP address.")

    def toggle_settings(self):
        w = self.settings_win
        if self.settings_visible:
            w.withdraw()
        else:
            w.update_idletasks()
            x = self.root.winfo_rootx() + 40
            y = self.root.winfo_rooty() + 60
            w.geometry(f"+{x}+{y}")
            w.deiconify()
            w.lift()
        self.settings_visible = not self.settings_visible

    # ---- updates
    def on_update_toggle(self):
        self.cfg["check_updates"] = self.upd_auto.get()
        self.save_config()

    def check_updates(self, manual=False):
        if manual:
            self.check_btn.state(["disabled"])
            self.upd_hint.set("Checking…")

        def work():
            try:
                info, err = updater.check(VERSION), None
            except Exception as ex:
                info, err = None, ex
            self.root.after(0, self._update_checked, info, err, manual)

        threading.Thread(target=work, daemon=True).start()

    def _update_checked(self, info, err, manual):
        if manual:
            self.check_btn.state(["!disabled"])
        if err is not None:
            if manual:
                self.upd_hint.set(f"Couldn't reach the update server. Check your connection and try again. ({err})")
            return
        if info is None:
            if manual:
                self.upd_hint.set(f"You're up to date. {VERSION} is the newest version.")
            return
        self.update_info = info
        self.upd_hint.set(f"Version {info['version']} is available.")
        self.update_btn.configure(text=f"Update to {info['version']}")
        if not self.update_btn.winfo_ismapped():
            self.update_btn.pack(side="right", padx=(0, 6), before=self.relay_lbl)
        if manual:
            self.start_update()

    def start_update(self):
        info = self.update_info
        if info is None or self.updating:
            return
        if not updater.can_install():
            msg = (f"Version {info['version']} is available. This copy can't update itself"
                   + (" because it's running from source." if not FROZEN else
                      " because its folder is read-only.") + " Open the download page?")
            if messagebox.askyesno("Update Soundboard", msg, parent=self.root):
                webbrowser.open(updater.PAGE)
            return
        notes = "".join(f"\n  •  {n}" for n in info.get("notes", [])[:8])
        msg = (f"Version {info['version']} is ready ({info['asset']['size'] / 1048576:.0f} MB)."
               + (f"\n\nWhat's new:{notes}" if notes else "")
               + "\n\nSoundboard will close, update and reopen. Your sounds and settings stay as they are.")
        if not messagebox.askyesno("Update Soundboard", msg, parent=self.root):
            return
        self.updating = True
        self.update_btn.state(["disabled"])
        self.status.configure(foreground=AMBER)
        self.set_status(f"Downloading version {info['version']}…")

        def progress(f):
            self.root.after(0, self.set_status, f"Downloading version {info['version']}… {int(f * 100)}%")

        def work():
            try:
                path, err = updater.download(info, VERSION, progress), None
            except Exception as ex:
                path, err = None, ex
            self.root.after(0, self._update_downloaded, path, err)

        threading.Thread(target=work, daemon=True).start()

    def _update_downloaded(self, path, err):
        self.status.configure(foreground=MUTED)
        if err is not None:
            self.updating = False
            self.update_btn.state(["!disabled"])
            self.set_status("⚠ The update didn't download.")
            messagebox.showerror("Update Soundboard", f"The update didn't download: {err}", parent=self.root)
            return
        self.set_status("Installing the update. Soundboard will reopen in a moment…")
        self.root.update()
        try:
            updater.launch_installer(path)
        except Exception as ex:
            self.updating = False
            self.update_btn.state(["!disabled"])
            messagebox.showerror("Update Soundboard", f"The update couldn't start: {ex}", parent=self.root)
            return
        self.on_close()

    # ---- first run
    def first_run_prompts(self):
        # the installer already made shortcuts; only an unzipped copy needs to offer them
        if FROZEN and self.first_run and not updater.is_installed():
            if messagebox.askyesno("Soundboard", "Add Soundboard to your desktop and Start menu?", parent=self.root):
                self.make_shortcuts()

    def make_shortcuts(self):
        exe = sys.executable
        q = lambda v: v.replace("'", "''")
        ps = (
            "$s = New-Object -ComObject WScript.Shell; "
            "foreach ($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {"
            " $l = $s.CreateShortcut((Join-Path $d 'Soundboard.lnk'));"
            f" $l.TargetPath = '{q(exe)}'; $l.WorkingDirectory = '{q(os.path.dirname(exe))}';"
            f" $l.IconLocation = '{q(exe)},0'; $l.Save() }}"
        )
        try:
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=20, check=True)
            self.set_status("Added Soundboard to your desktop and Start menu.")
        except Exception as ex:
            self.set_status(f"⚠ Couldn't add shortcuts: {ex}")

    def setup_help(self):
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title("Set up your mic")
        win.transient(self.root)
        win.resizable(False, False)
        body = tk.Frame(win, bg=PANEL, padx=28, pady=24)
        body.pack()
        tk.Label(body, text="One more step to reach your mic", bg=PANEL, fg=FG,
                 font=font(16, "semibold")).pack(anchor="w")
        steps = (
            "Soundboard plays sounds into a virtual microphone, and this PC doesn't have one yet.",
            "1.  Install VB-Audio Virtual Cable. It's free.",
            "2.  Restart your PC if the installer asks, then reopen Soundboard. It finds the cable "
            "and passes your real mic through it automatically.",
            "3.  In Discord or your game, choose CABLE Output as your microphone.",
            "Using SteelSeries Sonar? You don't need the cable. Choose SteelSeries Sonar - Microphone "
            "in Settings instead.",
        )
        for i, line in enumerate(steps):
            tk.Label(body, text=line, bg=PANEL, fg=FG if 0 < i < 4 else MUTED, font=font(10),
                     wraplength=430, justify="left").pack(anchor="w", pady=(10 if i in (1, 4) else 4, 0))
        btns = tk.Frame(body, bg=PANEL)
        btns.pack(fill="x", pady=(20, 0))
        ttk.Button(btns, text="Get VB-Cable", style="Primary.TButton",
                   command=lambda: webbrowser.open("https://vb-audio.com/Cable/")).pack(side="right")
        ttk.Button(btns, text="Open settings", command=lambda: (win.destroy(), self.settings_visible or
                                                                 self.toggle_settings())).pack(side="right", padx=8)
        ttk.Button(btns, text="Later", style="Quiet.TButton", command=win.destroy).pack(side="left")
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        win.geometry(f"+{max(0, x)}+{self.root.winfo_rooty() + 80}")

    def open_sounds_folder(self):
        os.makedirs(SOUNDS_DIR, exist_ok=True)
        os.startfile(SOUNDS_DIR)

    # ---- phone remote via relay
    def apply_relay(self):
        if self.relay is not None:
            self.relay.stop()
            self.relay = None
        if not (self.cfg["relay_enabled"] and self.cfg.get("relay_paired")):
            self.relay_lbl.configure(text="")
            return
        c = self.cfg
        self.relay = RelayClient(c["relay_url"], c["relay_device"], c["relay_secret"], c["relay_phone_key"],
                                 self.remote_state, self.tap, self.engine.stop_all,
                                 on_status=lambda s: self.root.after(0, self._relay_status, s))
        self.relay.start()
        self._relay_status("connecting…")

    def _relay_status(self, text):
        ok = text == "connected"
        self.relay_lbl.configure(text="●  Phone remote ready" if ok else f"●  Phone remote {text}",
                                 fg=MINT if ok else MUTED)

    def pair_dialog(self):
        if not self.cfg["relay_enabled"]:
            messagebox.showinfo("Phone remote", "The phone remote is turned off in config.json (relay_enabled).")
            return
        if self.relay is None:  # first pairing: only now does the app start talking to the relay
            self.cfg["relay_paired"] = True
            self.save_config()
            self.apply_relay()
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title("Pair a phone")
        win.transient(self.root)
        win.resizable(False, False)
        body = tk.Frame(win, bg=PANEL, padx=28, pady=24)
        body.pack()

        tk.Label(body, text="Pair a phone", bg=PANEL, fg=FG, font=font(16, "semibold")).grid(
            row=0, column=0, columnspan=2, sticky="w")
        tk.Label(body, text="Scan the square with your phone's camera, or type the number "
                            f"at {self.relay.display_host}.",
                 bg=PANEL, fg=MUTED, font=font(10), wraplength=440, justify="left").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(4, 18))

        if qrcode is not None:
            qr = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_L)
            qr.add_data(self.relay.phone_url)
            qr.make(fit=True)
            m = qr.get_matrix()
            cell = max(3, 184 // len(m))
            pad = 14
            size = cell * len(m) + pad * 2
            cv = tk.Canvas(body, width=size, height=size, bg=PANEL, highlightthickness=0)
            round_rect(cv, 0, 0, size, size, 12, fill=BONE, outline="")
            for y, rowm in enumerate(m):
                for x, on in enumerate(rowm):
                    if on:
                        cv.create_rectangle(pad + x * cell, pad + y * cell, pad + (x + 1) * cell,
                                            pad + (y + 1) * cell, fill=INK, outline="")
            cv.grid(row=2, column=0, sticky="nw")

        side = tk.Frame(body, bg=PANEL)
        side.grid(row=2, column=1, sticky="nw", padx=(24, 0))
        tk.Label(side, text="Pairing number", bg=PANEL, fg=MUTED, font=font(10)).pack(anchor="w")
        code_lbl = tk.Label(side, text="…", bg=PANEL, fg=AMBER, font=font(40, "semibold"))
        code_lbl.pack(anchor="w")
        exp_lbl = tk.Label(side, text="Getting a number…", bg=PANEL, fg=MUTED, font=font(9))
        exp_lbl.pack(anchor="w")
        tk.Label(side, text="Once it opens, tap Share, then Add to Home Screen, to keep it like an app.",
                 bg=PANEL, fg=MUTED, font=font(9), wraplength=210, justify="left").pack(anchor="w", pady=(18, 0))

        btns = tk.Frame(body, bg=PANEL)
        btns.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(22, 0))
        ttk.Button(btns, text="Done", style="Primary.TButton", command=win.destroy).pack(side="right")
        ttk.Button(btns, text="Copy link", command=lambda: (self.root.clipboard_clear(),
                   self.root.clipboard_append(self.relay.phone_url),
                   exp_lbl.configure(text="Link copied."))).pack(side="right", padx=8)
        ttk.Button(btns, text="Unpair all phones", style="Quiet.TButton",
                   command=lambda: (win.destroy(), self.unpair_phones())).pack(side="left")

        state = {"left": 0}
        self.pair_code_label = code_lbl  # for tests

        def countdown():
            if not win.winfo_exists():
                return
            if state["left"] <= 0:
                code_lbl.configure(text="…", fg=MUTED)
                exp_lbl.configure(text="This number expired. Close and reopen this window for a new one.")
                return
            exp_lbl.configure(text=f"Works for {state['left'] // 60}:{state['left'] % 60:02d}, one phone only.")
            state["left"] -= 1
            win.after(1000, countdown)

        def got(res, err):
            if not win.winfo_exists():
                return
            if err:
                code_lbl.configure(text="—", fg=MUTED)
                exp_lbl.configure(text=f"Couldn't get a number ({err}). The square still works.")
                return
            c = res["code"]
            code_lbl.configure(text=f"{c[:3]} {c[3:]}")
            state["left"] = int(res.get("expiresIn", 600))
            countdown()

        def fetch():
            try:
                for _ in range(50):
                    if self.relay is None or self.relay.connected:
                        break
                    time.sleep(0.2)
                res = self.relay.create_pair_code()
                self.root.after(0, got, res, None)
            except Exception as ex:
                self.root.after(0, got, None, ex)

        threading.Thread(target=fetch, daemon=True).start()
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + 60
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.pair_win = win  # for tests

    def unpair_phones(self):
        if not messagebox.askyesno("Unpair all phones", "Disconnect every paired phone or tablet?\n"
                                   "They'll need to pair again."):
            return
        self.cfg["relay_phone_key"] = secrets.token_urlsafe(18)
        self.save_config()
        self.cfg["relay_paired"] = False
        self.save_config()
        if self.relay is not None:
            self.relay.set_phone_key(self.cfg["relay_phone_key"])
            self.root.after(1500, self.apply_relay)  # let the new key reach the relay, then disconnect
        self.set_status("All phones unpaired. The phone remote stays off until you pair one again.")

    # ---- LAN remote
    def remote_state(self):
        return {"clips": [{"id": c["id"], "name": c["name"], "color": pad_color(c.get("color", i)),
                           "dur": round(self.clip_duration(c), 2), "fav": bool(c.get("fav"))}
                          for i, c in sorted(enumerate(list(self.cfg["clips"])), key=lambda ic: not ic[1].get("fav"))],
                "playing": sorted(self.engine.playing_ids())}

    def apply_remote(self):
        if self.remote is not None:
            self.remote.stop()
            self.remote = None
        if not self.cfg["remote_enabled"]:
            self.remote_url.set("(off)")
            return
        try:
            self.remote = RemoteServer(int(self.cfg["remote_port"]), self.cfg["remote_key"],
                                       self.remote_state, self.tap, self.engine.stop_all,
                                       hostname=self.cfg.get("remote_hostname", ""))
            self.remote.start()
            self.remote_url.set(self.remote.url)
        except Exception as ex:
            self.remote = None
            self.remote_url.set(f"failed to start: {ex}")

    def on_remote_toggle(self):
        self.cfg["remote_enabled"] = bool(self.remote_on.get())
        self.save_config()
        self.apply_remote()

    def on_hostname(self):
        h = self.host_var.get().strip()
        if h != self.cfg.get("remote_hostname", ""):
            self.cfg["remote_hostname"] = h
            self.save_config()
            if self.remote is not None:
                self.remote.hostname = h
                self.remote_url.set(self.remote.url)

    def new_remote_key(self):
        self.cfg["remote_key"] = secrets.token_urlsafe(9)
        self.save_config()
        self.apply_remote()

    def copy_remote_url(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.remote_url.get())
        self.set_status("Remote link copied.")

    # ---- devices / volume
    def on_device_change(self):
        self.cfg["mic_output"] = self.mic_var.get() or None
        self.cfg["monitor_output"] = self.mon_var.get() or None
        self.cfg["monitor_enabled"] = bool(self.mon_on.get())
        p = self.pass_var.get()
        self.cfg["passthrough_input"] = None if p in ("", OFF) else p
        self.save_config()
        self.apply_devices()

    def apply_devices(self, initial=False):
        e, problems = self.engine, []
        e.monitor_enabled = self.cfg["monitor_enabled"]
        e.allow_overlap = self.cfg["allow_overlap"]
        try:
            idx = find_device(self.cfg["mic_output"], "output")
            if idx is None:
                problems.append("no mic output device selected")
            e.mic.open(idx)
        except Exception as ex:
            problems.append(f"mic output failed: {ex}")
        try:
            want = self.cfg["monitor_enabled"] and self.cfg["monitor_output"] != self.cfg["mic_output"]
            e.monitor.open(find_device(self.cfg["monitor_output"], "output") if want else None)
        except Exception as ex:
            problems.append(f"monitor failed: {ex}")
        try:
            e.set_passthrough(find_device(self.cfg["passthrough_input"], "input"))
        except Exception as ex:
            problems.append(f"passthrough failed: {ex}")
        self.on_volume(save=False)
        threading.Thread(target=e.preload, args=([self.abs(c["path"]) for c in self.cfg["clips"]],), daemon=True).start()
        if problems:
            self.set_status("⚠ " + "; ".join(problems))
            if initial and not self.cfg["mic_output"]:
                self.root.after(600, self.setup_help)
        else:
            self.set_status(f"Sending to {self.cfg['mic_output']}")

    def on_volume(self, save=True):
        for k, v in self.vol_vars.items():
            self.cfg[k] = round(float(v.get()), 3)
        self.cfg["allow_overlap"] = bool(self.overlap.get())
        e = self.engine
        e.allow_overlap = self.cfg["allow_overlap"]
        e.mic.gain = self.cfg["sound_volume"]
        e.mic.ring_gain = self.cfg["passthrough_volume"]
        e.monitor.gain = self.cfg["monitor_volume"]
        if save:
            self.save_config()

    def set_status(self, text):
        self.status.configure(text=text)

    # ---- clips
    def add_sounds(self):
        audio = " ".join("*" + x for x in AUDIO_EXTS + media.EXTRA_AUDIO_EXTS)
        video = " ".join("*" + x for x in media.VIDEO_EXTS)
        types = [("Audio and video", audio + " " + video), ("Audio", audio), ("Video", video), ("All files", "*.*")]
        paths = filedialog.askopenfilenames(title="Add sounds or videos", filetypes=types)
        if not paths:
            return
        os.makedirs(SOUNDS_DIR, exist_ok=True)
        added, long_ids, videos = 0, [], []
        for src in paths:
            if media.needs_extract(src):
                if media.available():
                    videos.append(src)
                else:
                    messagebox.showerror("Can't read this file", f"{os.path.basename(src)} isn't an audio file "
                                         "this app can open. Use WAV, MP3, OGG, FLAC or OPUS.")
                continue
            info = sf.info(src)
            dest = self._unique_dest(os.path.basename(src))
            if os.path.abspath(src) != os.path.abspath(dest):
                shutil.copy2(src, dest)
            cid = self._add_clip(os.path.splitext(os.path.basename(src))[0], dest)
            if info.duration > LONG_CLIP_SECONDS:
                long_ids.append(cid)
            added += 1
        if added:
            self.save_config()
            self.render_clips()
            self.set_status(f"Added {added} sound{'s' if added != 1 else ''}.")
        for cid in long_ids:  # one at a time; each waits for its window to close
            self.trim(cid, wait=True)
        threading.Thread(target=self.engine.preload,
                         args=([self.abs(c["path"]) for c in self.cfg["clips"]],), daemon=True).start()
        if videos:
            self.extract_queue.extend(videos)
            if not self.extracting:
                self._next_extract()

    def _unique_dest(self, filename):
        dest = os.path.join(SOUNDS_DIR, filename)
        base, ext = os.path.splitext(dest)
        i = 1
        while os.path.exists(dest):
            dest = f"{base} ({i}){ext}"
            i += 1
        return dest

    def _add_clip(self, name, dest):
        cid = uuid.uuid4().hex[:8]
        self.cfg["clips"].append({
            "id": cid, "name": name, "path": os.path.relpath(dest, APP_DIR),
            "hotkey": "", "volume": 1.0, "color": len(self.cfg["clips"]) % len(PAD_COLORS),
        })
        return cid

    # ---- sound from video
    def _next_extract(self):
        if not self.extract_queue:
            self.extracting = False
            self.status.configure(foreground=MUTED)
            return
        self.extracting = True
        src = self.extract_queue.pop(0)
        name = os.path.splitext(os.path.basename(src))[0]
        dest = self._unique_dest(name + ".flac")
        self.status.configure(foreground=AMBER)
        self.set_status(f"Getting the sound from {os.path.basename(src)}…")
        self.root.configure(cursor="watch")

        def progress(f):
            self.root.after(0, self.set_status, f"Getting the sound from {os.path.basename(src)}… {int(f * 100)}%")

        def work():
            try:
                dur = media.extract_audio(src, dest, progress=progress)
                self.root.after(0, self._extract_done, src, name, dest, dur, None)
            except Exception as ex:
                try:
                    if os.path.exists(dest):
                        os.remove(dest)
                except OSError:
                    pass
                self.root.after(0, self._extract_done, src, name, dest, 0, ex)

        threading.Thread(target=work, daemon=True).start()

    def _extract_done(self, src, name, dest, dur, err):
        self.root.configure(cursor="")
        self.status.configure(foreground=MUTED)
        if err is not None:
            why = str(err) if isinstance(err, media.NoAudio) else f"It couldn't be read ({err})."
            self.set_status(f"⚠ No sound added from {os.path.basename(src)}.")
            messagebox.showerror("Couldn't get the sound", f"{os.path.basename(src)}: {why}")
            self._next_extract()
            return
        cid = self._add_clip(name, dest)
        self.save_config()
        self.render_clips()
        self.set_status(f"Added the sound from {os.path.basename(src)} ({dur:.1f} s).")
        if dur > LONG_CLIP_SECONDS:
            self.trim(cid, wait=True)
        threading.Thread(target=self.engine.preload, args=([self.abs(self.clip(cid)["path"])]
                                                           if self.clip(cid) else [],), daemon=True).start()
        self._next_extract()

    # ---- trimming
    def trim(self, cid, wait=False):
        c = self.clip(cid)
        if not c:
            return
        source = self.abs(c.get("source") or c["path"])
        if not os.path.exists(source):
            messagebox.showerror("Trim", f"The original file for “{c['name']}” is missing:\n{source}")
            return
        mon = find_device(self.cfg["monitor_output"], "output") if self.cfg["monitor_enabled"] else None
        dlg = TrimDialog(self.root, c["name"], source, selection=c.get("trim"),
                         color=pad_color(c.get("color", 0)),
                         fades=c.get("fades", (5, 30)), preview_device=mon,
                         preview_settings=_wasapi_settings(),
                         on_save=lambda d, sel, fades: self._save_trim(cid, source, d, sel, fades))
        if wait:
            self.root.wait_window(dlg.win)

    def _save_trim(self, cid, source, dlg, sel, fades):
        c = self.clip(cid)
        if not c:
            return
        out_dir = os.path.join(SOUNDS_DIR, "trimmed")
        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, f"{cid}.wav")
        self.engine.stop(cid)
        self.engine.forget(self.abs(c["path"]))
        self.engine.forget(out)
        try:
            dlg.export(out)
        except Exception as ex:
            messagebox.showerror("Trim", f"Couldn't save the trimmed clip: {ex}")
            return
        self.durs.pop(out, None)
        c["source"] = os.path.relpath(source, APP_DIR)
        c["path"] = os.path.relpath(out, APP_DIR)
        c["trim"] = [round(sel[0], 4), round(sel[1], 4)]
        c["fades"] = list(fades)
        self.save_config()
        threading.Thread(target=self.engine.preload, args=([out],), daemon=True).start()
        self.set_status(f"Trimmed “{c['name']}” to {sel[1] - sel[0]:.1f} s.")

    def untrim(self, cid):
        c = self.clip(cid)
        if not c or not c.get("source"):
            return
        self.engine.stop(cid)
        self.engine.forget(self.abs(c["path"]))
        c["path"] = c.pop("source")
        c.pop("trim", None)
        c.pop("fades", None)
        self.save_config()
        self.set_status(f"“{c['name']}” is back to the full recording.")

    @staticmethod
    def abs(path):
        return path if os.path.isabs(path) else os.path.join(APP_DIR, path)

    def clip(self, cid):
        return next((c for c in self.cfg["clips"] if c["id"] == cid), None)

    def play(self, cid):
        c = self.clip(cid)
        if not c:
            return
        try:
            self.engine.play(cid, self.abs(c["path"]), c.get("volume", 1.0))
        except Exception as ex:
            self.root.after(0, self.set_status, f"⚠ Couldn't play {c['name']}: {ex}")

    def tap(self, cid):
        """A click on a pad, or a tap on a phone: plays the clip, or stops it if it's already playing.
        Hotkeys keep using play(), so pressing one again restarts the clip."""
        if cid in self.engine.playing_ids():
            self.engine.stop(cid)
        else:
            self.play(cid)

    def clip_duration(self, c):
        p = self.abs(c["path"])
        if p not in self.durs:
            try:
                self.durs[p] = sf.info(p).duration
            except Exception:
                self.durs[p] = 0.0
        return self.durs[p]

    def render_clips(self):
        for w in self.grid.winfo_children():
            w.destroy()
        self.tiles = {}
        for i in range(8):
            self.grid.columnconfigure(i, weight=1 if i < self.COLS else 0, uniform="col" if i < self.COLS else "")
        clips = self.cfg["clips"]
        for n, c in enumerate(clips):
            c.setdefault("color", n % len(PAD_COLORS))
        q = self.search_var.get().strip().lower()
        shown = [c for c in clips if q in c["name"].lower()] if q else clips
        favs = [c for c in shown if c.get("fav")]
        rest = [c for c in shown if not c.get("fav")]
        if clips and not shown:
            empty = tk.Frame(self.grid, bg=BG)
            empty.grid(row=0, column=0, columnspan=self.COLS, sticky="w", padx=6, pady=40)
            tk.Label(empty, text=f"No sounds match \u201c{self.search_var.get().strip()}\u201d", bg=BG, fg=FG,
                     font=font(15, "semibold")).pack(anchor="w")
            tk.Label(empty, text="Check the spelling, or press Esc in the search box to see every sound.",
                     bg=BG, fg=MUTED, font=font(10)).pack(anchor="w", pady=(4, 0))
        if not clips:
            empty = tk.Frame(self.grid, bg=BG)
            empty.grid(row=0, column=0, columnspan=self.COLS, sticky="w", padx=6, pady=40)
            tk.Label(empty, text="No sounds yet", bg=BG, fg=FG, font=font(15, "semibold")).pack(anchor="w")
            tk.Label(empty, text="Add audio clips or videos and each one becomes a pad. Right-click a pad "
                                 "to trim it, give it a hotkey or change its color.",
                     bg=BG, fg=MUTED, font=font(10), wraplength=460, justify="left").pack(anchor="w", pady=(4, 0))
        # favorites sit in their own group at the top; the heading only appears when there are both groups
        groups = [("Favorites", favs), ("Other sounds", rest)] if favs and rest else [("", favs or rest)]
        placed, row = [], 0
        for title, group in groups:
            if title:
                head = tk.Frame(self.grid, bg=BG)
                head.grid(row=row, column=0, columnspan=self.COLS, sticky="ew", padx=7, pady=(10 if row else 2, 0))
                if title == "Favorites":
                    star = tk.Canvas(head, width=14, height=14, bg=BG, highlightthickness=0)
                    star.create_polygon(star_points(7, 7.5, 6.5), fill=AMBER, outline="")
                    star.pack(side="left", padx=(0, 5))
                tk.Label(head, text=title, bg=BG, fg=MUTED, font=font(10, "semibold")).pack(side="left")
                row += 1
            for k, c in enumerate(group):
                placed.append((row + k // self.COLS, k % self.COLS, c))
            row += (len(group) + self.COLS - 1) // self.COLS
        for r, col_i, c in placed:
            cv = tk.Canvas(self.grid, height=PAD_H, bg=BG, highlightthickness=0, cursor="hand2", takefocus=1)
            cv.grid(row=r, column=col_i, sticky="nsew", padx=6, pady=6)
            cid = c["id"]
            self.tiles[cid] = {"cv": cv, "clip": c, "hover": False, "playing": False, "progress": 0.0}
            cv.bind("<Configure>", lambda e, cid=cid: self._draw_pad(cid))
            cv.bind("<Button-1>", lambda e, cid=cid: self._pad_click(e, cid))
            cv.bind("<Key-f>", lambda e, cid=cid: self.toggle_fav(cid))
            cv.bind("<Button-3>", lambda e, cid=cid: self.clip_menu(e, cid))
            cv.bind("<Enter>", lambda e, cid=cid: self._hover(cid, True))
            cv.bind("<Leave>", lambda e, cid=cid: self._hover(cid, False))
            cv.bind("<Return>", lambda e, cid=cid: self.tap(cid))
            cv.bind("<space>", lambda e, cid=cid: self.tap(cid))
            cv.bind("<FocusIn>", lambda e, cid=cid: self._draw_pad(cid))
            cv.bind("<FocusOut>", lambda e, cid=cid: self._draw_pad(cid))
        hk = self.cfg["stop_hotkey"]
        self.stop_hk_btn.configure(text=f"Stop key: {hk}" if hk else "Set a stop key")

    def _draw_pad(self, cid):
        t = self.tiles.get(cid)
        if not t:
            return
        cv, c = t["cv"], t["clip"]
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 20:
            return
        col = pad_color(c.get("color", 0))
        lit = t["playing"]
        fill = col if lit else (pad_hover(col) if t["hover"] else unlit(col))
        text = INK if lit else FG
        sub = mix(col, INK, 0.62) if lit else mix(MUTED, col, 0.35)
        cv.delete("all")
        if cv == self.root.focus_get():
            round_rect(cv, 0, 0, w, h, 14, fill="", outline=AMBER, width=2)
        round_rect(cv, 3, 3, w - 3, h - 3, 11, fill=fill, outline="")
        if not lit:  # full-colour lip so the colour still reads when the pad is dark
            cv.create_line(14, 4.5, w - 14, 4.5, fill=col, width=3, capstyle="round")
        name = c["name"] if len(c["name"]) <= 48 else c["name"][:46] + "…"
        cv.create_text(15, 13, anchor="nw", text=name, fill=text, font=font(12, "pad"), width=w - 52)
        sx, sy = w - 21, 21
        if c.get("fav"):
            cv.create_polygon(star_points(sx, sy, 7.5), fill=INK if lit else AMBER, outline="")
        elif t["hover"]:  # a quiet outline shows where to click to favorite
            cv.create_polygon(star_points(sx, sy, 7.5), fill="", outline=sub, width=1.3)
        cv.create_text(15, h - 12, anchor="sw", text=c.get("hotkey") or "", fill=sub, font=font(9, "cond"))
        d = self.clip_duration(c)
        right = w - 15
        if d:
            label = f"{d:.1f} s" if d < 10 else f"{int(d // 60)}:{int(d % 60):02d}"
            item = cv.create_text(right, h - 12, anchor="se", text=label, fill=sub, font=font(9, "cond"))
            right = cv.bbox(item)[0] - 10
        vol = int(round(float(c.get("volume", 1.0)) * 100))
        if vol != 100:  # boosted sounds read in amber so they're easy to spot
            cv.create_text(right, h - 12, anchor="se", text=f"{vol}%",
                           fill=(INK if lit else AMBER) if vol > 100 else sub, font=font(9, "semibold"))
        if lit:
            x1 = 6 + (w - 12) * min(1.0, t["progress"])
            cv.create_rectangle(6, h - 7, w - 6, h - 5, fill=mix(col, INK, 0.25), outline="")
            cv.create_rectangle(6, h - 7, x1, h - 5, fill=INK, outline="")

    def _pad_click(self, e, cid):
        if e.x > e.widget.winfo_width() - 40 and e.y < 40:  # the star corner
            self.toggle_fav(cid)
        else:
            self.tap(cid)

    def toggle_fav(self, cid):
        c = self.clip(cid)
        if not c:
            return
        c["fav"] = not c.get("fav")
        self.save_config()
        self.render_clips()
        self.set_status(f"Added {c['name']} to favorites." if c["fav"] else f"Removed {c['name']} from favorites.")

    def _hover(self, cid, on):
        if cid in self.tiles:
            self.tiles[cid]["hover"] = on
            self._draw_pad(cid)

    def _tick(self):
        prog = self.engine.progress()
        for cid, t in self.tiles.items():
            p = prog.get(cid)
            playing = p is not None
            if playing != t["playing"] or (playing and abs(p - t["progress"]) > 0.004):
                t["playing"], t["progress"] = playing, (p or 0.0)
                self._draw_pad(cid)
        self.root.after(40, self._tick)

    def clip_menu(self, event, cid):
        style = dict(tearoff=0, bg=PANEL, fg=FG, activebackground=EDGE, activeforeground=FG,
                     selectcolor=AMBER, font=font(10), bd=0)
        m = tk.Menu(self.root, **style)
        c = self.clip(cid)
        m.add_command(label="Play", command=lambda: self.play(cid))
        m.add_command(label="Stop", command=lambda: self.engine.stop(cid))
        m.add_command(label="Remove from favorites" if c.get("fav") else "Add to favorites",
                      command=lambda: self.toggle_fav(cid))
        m.add_separator()
        m.add_command(label="Trim…", command=lambda: self.trim(cid))
        if c.get("source"):
            m.add_command(label="Undo trim", command=lambda: self.untrim(cid))
        m.add_command(label="Rename…", command=lambda: self.rename(cid))
        colors = tk.Menu(m, **style)
        self._color_var = tk.IntVar(value=int(c.get("color", 0)) % len(PAD_COLORS))
        for i, (label, _) in enumerate(PAD_COLORS):
            colors.add_radiobutton(label=label, variable=self._color_var, value=i,
                                   command=lambda i=i: self.set_color(cid, i))
        m.add_cascade(label="Color", menu=colors)
        m.add_command(label="Volume…", command=lambda: self.set_volume(cid))
        m.add_separator()
        m.add_command(label="Set hotkey…", command=lambda: self.set_hotkey(cid))
        if c.get("hotkey"):
            m.add_command(label="Clear hotkey", command=lambda: self._assign_hotkey(cid, ""))
        m.add_separator()
        m.add_command(label="Move left", command=lambda: self.move(cid, -1))
        m.add_command(label="Move right", command=lambda: self.move(cid, 1))
        m.add_separator()
        m.add_command(label="Remove", command=lambda: self.remove(cid))
        m.tk_popup(event.x_root, event.y_root)

    def set_color(self, cid, i):
        c = self.clip(cid)
        if c:
            c["color"] = i
            self.save_config()
            self._draw_pad(cid)

    def rename(self, cid):
        c = self.clip(cid)
        new = simpledialog.askstring("Rename", "Name:", initialvalue=c["name"], parent=self.root)
        if new and new.strip():
            c["name"] = new.strip()
            self.save_config()
            self.render_clips()

    def set_volume(self, cid):
        """Per-sound volume from silent to 1000%. The slider's left half covers 0-100% and its right half
        100-1000% on a log scale, so normal adjustments and big boosts both get room. Changes apply live."""
        c = self.clip(cid)
        old = float(c.get("volume", 1.0))
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title("Sound volume")
        win.transient(self.root)
        win.resizable(False, False)
        box = tk.Frame(win, bg=PANEL, padx=28, pady=22)
        box.pack()
        tk.Label(box, text=c["name"], bg=PANEL, fg=FG, font=font(15, "semibold")).pack(anchor="w")
        tk.Label(box, text="Only this sound changes. Past 100% it's pushed into saturation, so it gets louder "
                           "and crunchier.", bg=PANEL, fg=MUTED, font=font(10), wraplength=380,
                 justify="left").pack(anchor="w", pady=(4, 14))
        row = tk.Frame(box, bg=PANEL)
        row.pack(fill="x")
        readout = tk.Label(row, bg=PANEL, fg=FG, font=font(26, "semibold"), width=5, anchor="w")
        readout.pack(side="left")
        word = tk.Label(row, bg=PANEL, fg=MUTED, font=font(11))
        word.pack(side="left", padx=(4, 0), pady=(10, 0))

        to_pos = lambda vol: vol / 2 if vol <= 1 else 0.5 + math.log10(min(10.0, vol)) / 2
        to_vol = lambda pos: pos * 2 if pos <= 0.5 else 10 ** ((pos - 0.5) * 2)
        pos = tk.DoubleVar(value=to_pos(old))

        def describe(vol):
            pct = int(round(vol * 100))
            readout.configure(text=f"{pct}%", fg=AMBER if pct > 100 else FG)
            word.configure(text="Muted" if pct == 0 else "Quiet" if pct < 70 else "Normal" if pct <= 130 else
                           "Loud" if pct <= 300 else "Very loud" if pct < 1000 else "Maximum")

        def apply(vol):
            vol = round(max(0.0, min(10.0, vol)), 2)
            c["volume"] = vol
            self.engine.set_gain(cid, vol)
            describe(vol)
            self._draw_pad(cid)
            return vol

        def on_slide(_=None):
            v = to_vol(pos.get())
            # snap to 100% near the middle so "normal" is easy to land on
            apply(1.0 if abs(v - 1.0) < 0.04 else v)

        sl = theme.slider(box, pos, on_slide, to=1.0)
        sl.configure(resolution=0.002, length=380)
        sl.pack(fill="x", pady=(10, 2))
        ticks = tk.Frame(box, bg=PANEL)
        ticks.pack(fill="x")
        for text, side in (("0%", "left"), ("1000%", "right")):
            tk.Label(ticks, text=text, bg=PANEL, fg=MUTED, font=font(9)).pack(side=side)
        tk.Label(ticks, text="100%", bg=PANEL, fg=MUTED, font=font(9)).place(relx=0.5, anchor="n")

        presets = tk.Frame(box, bg=PANEL)
        presets.pack(fill="x", pady=(14, 0))

        def preset(vol):
            pos.set(to_pos(vol))
            apply(vol)

        for label, vol in (("Quiet", 0.5), ("Normal", 1.0), ("Loud", 2.0), ("Very loud", 4.0), ("Max", 10.0)):
            ttk.Button(presets, text=label, command=lambda v=vol: preset(v)).pack(side="left", padx=(0, 6))

        btns = tk.Frame(box, bg=PANEL)
        btns.pack(fill="x", pady=(20, 0))

        def done():
            self.save_config()
            win.destroy()

        def cancel():
            pos.set(to_pos(old))
            apply(old)
            win.destroy()

        ttk.Button(btns, text="Done", style="Primary.TButton", command=done).pack(side="right")
        ttk.Button(btns, text="Cancel", command=cancel).pack(side="right", padx=8)
        ttk.Button(btns, text="Play to test", style="Quiet.TButton", command=lambda: self.tap(cid)).pack(side="left")
        win.protocol("WM_DELETE_WINDOW", cancel)
        win.bind("<Escape>", lambda _: cancel())
        win.bind("<Return>", lambda _: done())
        describe(old)
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_reqheight()) // 3
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        win.grab_set()
        sl.focus_set()

    def move(self, cid, d):
        """Swap with the next pad in the same group (favorites or the rest), so the move is always visible."""
        clips = self.cfg["clips"]
        me = self.clip(cid)
        group = [i for i, c in enumerate(clips) if bool(c.get("fav")) == bool(me.get("fav"))]
        k = next(k for k, i in enumerate(group) if clips[i]["id"] == cid)
        if 0 <= k + d < len(group):
            i, j = group[k], group[k + d]
            clips[i], clips[j] = clips[j], clips[i]
            self.save_config()
            self.render_clips()

    def remove(self, cid):
        c = self.clip(cid)
        if not messagebox.askyesno("Remove", f"Remove “{c['name']}” from the board?\n"
                                   "(The audio file stays in the sounds folder.)"):
            return
        self.engine.stop(cid)
        self.engine.forget(self.abs(c["path"]))
        self.cfg["clips"] = [x for x in self.cfg["clips"] if x["id"] != cid]
        self.save_config()
        self.render_clips()
        self.register_hotkeys()

    # ---- hotkeys
    def capture_hotkey(self, title, on_done):
        if keyboard is None:
            messagebox.showerror("Hotkeys unavailable", "The 'keyboard' package isn't installed.")
            return
        if self.capturing:
            return
        self.capturing = True
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title(title)
        win.transient(self.root)
        win.resizable(False, False)
        box = tk.Frame(win, bg=PANEL, padx=32, pady=24)
        box.pack()
        tk.Label(box, text="Press the keys you want", bg=PANEL, fg=FG, font=font(14, "semibold")).pack(anchor="w")
        tk.Label(box, text="Combinations like Ctrl+Shift+1 work. Press Esc to cancel.", bg=PANEL, fg=MUTED,
                 font=font(10)).pack(anchor="w", pady=(4, 0))
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_height()) // 3
        win.geometry(f"+{x}+{y}")
        clear_hotkeys()  # so the capture doesn't fire existing ones

        def worker():
            try:
                hk = keyboard.read_hotkey(suppress=False)
            except Exception:
                hk = "esc"
            self.root.after(0, finish, hk)

        def finish(hk):
            self.capturing = False
            win.destroy()
            if hk != "esc":
                on_done(hk)
            self.register_hotkeys()

        threading.Thread(target=worker, daemon=True).start()

    def set_hotkey(self, cid):
        self.capture_hotkey("Set hotkey", lambda hk: self._assign_hotkey(cid, hk))

    def _assign_hotkey(self, cid, hk):
        if hk:
            for c in self.cfg["clips"]:
                if c["hotkey"] == hk and c["id"] != cid:
                    c["hotkey"] = ""  # steal it from the other clip
            if self.cfg["stop_hotkey"] == hk:
                self.cfg["stop_hotkey"] = ""
        self.clip(cid)["hotkey"] = hk
        self.save_config()
        self.render_clips()
        self.register_hotkeys()

    def set_stop_hotkey(self):
        def done(hk):
            for c in self.cfg["clips"]:
                if c["hotkey"] == hk:
                    c["hotkey"] = ""
            self.cfg["stop_hotkey"] = hk
            self.save_config()
            self.render_clips()
        self.capture_hotkey("Stop-all hotkey", done)

    def register_hotkeys(self):
        if keyboard is None:
            return
        clear_hotkeys()
        bad = []
        for c in self.cfg["clips"]:
            if c.get("hotkey"):
                try:
                    keyboard.add_hotkey(c["hotkey"], self.play, args=(c["id"],))
                except Exception:
                    bad.append(c["hotkey"])
        if self.cfg.get("stop_hotkey"):
            try:
                keyboard.add_hotkey(self.cfg["stop_hotkey"], self.engine.stop_all)
            except Exception:
                bad.append(self.cfg["stop_hotkey"])
        if bad:
            self.set_status("⚠ Couldn't register hotkey(s): " + ", ".join(bad))

    def on_close(self):
        if keyboard is not None:
            try:
                keyboard.unhook_all()
            except Exception:
                pass
        if self.remote is not None:
            self.remote.stop()
        if self.relay is not None:
            self.relay.stop()
        self.engine.shutdown()
        self.root.destroy()


def star_points(cx, cy, r):
    """A five-pointed star's outline for a Tk canvas polygon."""
    import math
    pts = []
    for k in range(10):
        a = -math.pi / 2 + k * math.pi / 5
        rr = r if k % 2 == 0 else r * 0.45
        pts += [cx + rr * math.cos(a), cy + rr * math.sin(a)]
    return pts


def clear_hotkeys():
    """Remove every registered hotkey. keyboard 0.13.5's unhook_all_hotkeys() raises AttributeError until the
    first hotkey has been added (its listener isn't set up yet), which used to break capturing the first one."""
    try:
        keyboard.unhook_all_hotkeys()
    except Exception:
        pass


_instance_mutex = None


def already_running():
    """True if another Soundboard is open (two would fight over hotkeys and the phone link)."""
    global _instance_mutex
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        _instance_mutex = k32.CreateMutexW(None, False, "Local\\SoundboardApp.SingleInstance")
        return k32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return False


def main():
    if already_running():
        r = tk.Tk()
        r.withdraw()
        messagebox.showinfo("Soundboard", "Soundboard is already open. Look for it on your taskbar.")
        r.destroy()
        return
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
        # own taskbar identity, so Windows shows our icon instead of Python's
        windll.shell32.SetCurrentProcessExplicitAppUserModelID("soundboard.app")
    except Exception:
        pass
    root = tk.Tk()
    ico = os.path.join(RES_DIR, "soundboard.ico")
    if os.path.exists(ico):
        try:
            root.iconbitmap(default=ico)
        except Exception:
            pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
