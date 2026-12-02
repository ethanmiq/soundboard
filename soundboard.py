"""Soundboard - play audio clips through your microphone.

Clips are mixed into an output device that feeds your mic (e.g. "SteelSeries Sonar -
Microphone" or VB-Audio "CABLE Input"), and optionally to a monitor device so you hear
them too. Optional mic passthrough mixes your real mic into the same output (needed for
VB-Cable setups; not needed with Sonar, which already mixes your headset mic in).
"""
import collections
import json
import os
import secrets
import shutil
import threading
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

try:
    import qrcode
except Exception:  # pragma: no cover
    qrcode = None

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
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
    "relay_url": "https://soundboard.ethmai.com",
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

    def _callback(self, out, frames, _time, _status):
        out.fill(0)
        with self.lock:
            alive = []
            for v in self.voices:
                if v.stopped:
                    continue
                n = min(frames, len(v.data) - v.pos)
                out[:n] += v.data[v.pos:v.pos + n] * v.gain
                v.pos += n
                if v.pos < len(v.data):
                    alive.append(v)
            self.voices = alive
        out *= self.gain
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

    def stop_all(self):
        self.mic.stop()
        self.monitor.stop()

    def playing_ids(self):
        return self.mic.playing_ids() | self.monitor.playing_ids()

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
BG, PANEL, FG, MUTED = "#16181d", "#1f2229", "#e8e8ea", "#8a8f99"
TILE, TILE_HOVER, TILE_PLAYING, ACCENT = "#2a2e37", "#343946", "#2f6f4f", "#4caf7d"


class App:
    COLS = 4

    def __init__(self, root):
        self.root = root
        self.cfg = self.load_config()
        self.save_config()  # persist generated defaults (e.g. the remote key)
        self.engine = Engine()
        self.tiles = {}
        self.capturing = False
        self.remote = None
        self.relay = None

        root.title("Soundboard")
        root.configure(bg=BG)
        root.geometry("760x560")
        root.minsize(560, 400)
        self._style()
        self._build()
        self.apply_devices(initial=True)
        self.render_clips()
        self.register_hotkeys()
        self.apply_remote()
        self.apply_relay()
        self._tick()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---- config
    def load_config(self):
        cfg = dict(DEFAULT_CONFIG)
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, encoding="utf-8") as f:
                    cfg.update(json.load(f))
            except Exception:
                pass
        if not cfg["mic_output"]:
            cfg["mic_output"] = guess_mic_output()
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
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, fieldbackground=PANEL)
        s.configure("Panel.TFrame", background=PANEL)
        s.configure("Panel.TLabel", background=PANEL, foreground=FG)
        s.configure("Muted.TLabel", background=PANEL, foreground=MUTED)
        s.configure("Status.TLabel", background=BG, foreground=MUTED)
        s.configure("Panel.TCheckbutton", background=PANEL, foreground=FG)
        s.map("Panel.TCheckbutton", background=[("active", PANEL)])
        s.configure("TButton", background=TILE, foreground=FG, borderwidth=0, padding=(12, 6))
        s.map("TButton", background=[("active", TILE_HOVER)])
        s.configure("Accent.TButton", background=ACCENT, foreground="#0d1a12")
        s.map("Accent.TButton", background=[("active", "#5cc28d")])
        s.configure("TCombobox", fieldbackground=TILE, background=TILE, foreground=FG,
                    arrowcolor=FG, selectbackground=TILE, selectforeground=FG)
        s.configure("Horizontal.TScale", background=PANEL, troughcolor=TILE)
        for sty in ("TEntry", "TSpinbox"):
            s.configure(sty, fieldbackground=TILE, foreground=FG, insertcolor=FG, bordercolor=TILE_HOVER,
                        lightcolor=TILE, darkcolor=TILE, arrowcolor=FG, background=TILE)
        s.map("TEntry", fieldbackground=[("readonly", PANEL)])
        for sty in ("Horizontal.TScrollbar", "Vertical.TScrollbar"):
            s.configure(sty, background=TILE_HOVER, troughcolor=BG, bordercolor=BG, arrowcolor=MUTED,
                        lightcolor=TILE_HOVER, darkcolor=TILE_HOVER)
        self.root.option_add("*TCombobox*Listbox.background", PANEL)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)

    def _build(self):
        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=12, pady=(12, 6))
        ttk.Button(top, text="+ Add sounds", style="Accent.TButton",
                   command=self.add_sounds).pack(side="left")
        ttk.Button(top, text="■ Stop all", command=self.engine.stop_all).pack(side="left", padx=8)
        self.stop_hk_btn = ttk.Button(top, command=self.set_stop_hotkey)
        self.stop_hk_btn.pack(side="left")
        self.settings_btn = ttk.Button(top, text="Settings ▾", command=self.toggle_settings)
        self.settings_btn.pack(side="right")
        ttk.Button(top, text="📱 Pair a phone", command=self.pair_dialog).pack(side="right", padx=8)
        self.relay_lbl = tk.Label(top, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.relay_lbl.pack(side="right", padx=(0, 4))

        self.settings = ttk.Frame(self.root, style="Panel.TFrame", padding=12)
        self._build_settings(self.settings)
        self.settings_visible = False

        # scrollable grid
        wrap = tk.Frame(self.root, bg=BG)
        wrap.pack(fill="both", expand=True, padx=12, pady=6)
        self.wrap = wrap
        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.grid = tk.Frame(self.canvas, bg=BG)
        self.grid.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.grid_win = self.canvas.create_window((0, 0), window=self.grid, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.grid_win, width=e.width))
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.canvas.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(int(-e.delta / 120), "units"))

        self.status = ttk.Label(self.root, style="Status.TLabel", anchor="w")
        self.status.pack(fill="x", padx=12, pady=(0, 8))

    def _build_settings(self, f):
        outs = [n for _, n in list_devices("output")]
        ins = [OFF] + [n for _, n in list_devices("input")]
        f.columnconfigure(1, weight=1)

        def row(r, label, widget, extra=None):
            ttk.Label(f, text=label, style="Panel.TLabel").grid(row=r, column=0, sticky="w", pady=4, padx=(0, 10))
            widget.grid(row=r, column=1, sticky="ew", pady=4)
            if extra is not None:
                extra.grid(row=r, column=2, sticky="w", padx=(10, 0))

        self.mic_var = tk.StringVar(value=self.cfg["mic_output"] or "")
        cb = ttk.Combobox(f, textvariable=self.mic_var, values=outs, state="readonly")
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_device_change())
        row(0, "Send to mic via", cb)

        self.mon_var = tk.StringVar(value=self.cfg["monitor_output"] or "")
        self.mon_on = tk.BooleanVar(value=self.cfg["monitor_enabled"])
        cb = ttk.Combobox(f, textvariable=self.mon_var, values=outs, state="readonly")
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_device_change())
        chk = ttk.Checkbutton(f, text="Hear it", variable=self.mon_on, style="Panel.TCheckbutton",
                              command=self.on_device_change)
        row(1, "Monitor on", cb, chk)

        self.pass_var = tk.StringVar(value=self.cfg["passthrough_input"] or OFF)
        cb = ttk.Combobox(f, textvariable=self.pass_var, values=ins, state="readonly")
        cb.bind("<<ComboboxSelected>>", lambda e: self.on_device_change())
        row(2, "Mic passthrough", cb)
        ttk.Label(f, text="Only for VB-Cable setups — Sonar already mixes your headset mic in.",
                  style="Muted.TLabel").grid(row=3, column=1, sticky="w")

        self.vol_vars = {}
        for r, (key, label) in enumerate(
            [("sound_volume", "Sound volume"), ("monitor_volume", "Monitor volume"),
             ("passthrough_volume", "Passthrough volume")], start=4):
            v = tk.DoubleVar(value=self.cfg[key])
            self.vol_vars[key] = v
            ttk.Scale(f, from_=0, to=1.5, variable=v, command=lambda _=None: self.on_volume()).grid(
                row=r, column=1, sticky="ew", pady=4)
            ttk.Label(f, text=label, style="Panel.TLabel").grid(row=r, column=0, sticky="w", padx=(0, 10))

        self.overlap = tk.BooleanVar(value=self.cfg["allow_overlap"])
        ttk.Checkbutton(f, text="Let clips overlap (off = new clip stops the others)",
                        variable=self.overlap, style="Panel.TCheckbutton",
                        command=self.on_volume).grid(row=7, column=1, sticky="w", pady=(6, 0))

        self.remote_on = tk.BooleanVar(value=self.cfg["remote_enabled"])
        self.remote_url = tk.StringVar()
        url = ttk.Entry(f, textvariable=self.remote_url, state="readonly")
        chk = ttk.Checkbutton(f, text="On", variable=self.remote_on, style="Panel.TCheckbutton",
                              command=self.on_remote_toggle)
        row(8, "LAN remote (advanced)", url, chk)
        btns = tk.Frame(f, bg=PANEL)
        btns.grid(row=9, column=1, sticky="w")
        ttk.Button(btns, text="Copy link", command=self.copy_remote_url).pack(side="left")
        ttk.Button(btns, text="New link (revoke old)", command=self.new_remote_key).pack(side="left", padx=8)
        ttk.Label(f, text="Open the link in Safari on a device on the same Wi-Fi, then Share → Add to Home Screen.",
                  style="Muted.TLabel").grid(row=10, column=1, sticky="w", pady=(4, 0))
        self.host_var = tk.StringVar(value=self.cfg.get("remote_hostname", ""))
        host = ttk.Entry(f, textvariable=self.host_var)
        host.bind("<Return>", lambda e: self.on_hostname())
        host.bind("<FocusOut>", lambda e: self.on_hostname())
        row(11, "Remote hostname", host)
        ttk.Label(f, text="Optional: a local DNS name pointing at this PC (blank = use its IP).",
                  style="Muted.TLabel").grid(row=12, column=1, sticky="w")

    def toggle_settings(self):
        if self.settings_visible:
            self.settings.pack_forget()
            self.settings_btn.configure(text="Settings ▾")
        else:
            self.settings.pack(fill="x", padx=12, pady=6, before=self.wrap)
            self.settings_btn.configure(text="Settings ▴")
        self.settings_visible = not self.settings_visible

    # ---- phone remote via relay
    def apply_relay(self):
        if self.relay is not None:
            self.relay.stop()
            self.relay = None
        if not self.cfg["relay_enabled"]:
            self.relay_lbl.configure(text="")
            return
        c = self.cfg
        self.relay = RelayClient(c["relay_url"], c["relay_device"], c["relay_secret"], c["relay_phone_key"],
                                 self.remote_state, self.play, self.engine.stop_all,
                                 on_status=lambda s: self.root.after(0, self._relay_status, s))
        self.relay.start()
        self._relay_status("connecting…")

    def _relay_status(self, text):
        ok = text == "connected"
        self.relay_lbl.configure(text=("● phone remote ready" if ok else f"● phone remote {text}"),
                                 fg=ACCENT if ok else MUTED)

    def pair_dialog(self):
        if self.relay is None:
            messagebox.showinfo("Phone remote", "The phone remote is turned off in config.json (relay_enabled).")
            return
        win = tk.Toplevel(self.root, bg=PANEL)
        win.title("Pair a phone")
        win.transient(self.root)
        win.resizable(False, False)
        body = tk.Frame(win, bg=PANEL, padx=28, pady=22)
        body.pack()

        tk.Label(body, text="Scan with your phone's camera", bg=PANEL, fg=FG,
                 font=("Segoe UI Semibold", 12)).pack()
        if qrcode is not None:
            qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_L)
            qr.add_data(self.relay.phone_url)
            qr.make(fit=True)
            m = qr.get_matrix()
            cell = max(3, 220 // len(m))
            size = cell * len(m)
            cv = tk.Canvas(body, width=size, height=size, bg="white", highlightthickness=0)
            for y, rowm in enumerate(m):
                for x, on in enumerate(rowm):
                    if on:
                        cv.create_rectangle(x * cell, y * cell, (x + 1) * cell, (y + 1) * cell,
                                            fill="black", outline="")
            cv.pack(pady=(10, 16))

        tk.Label(body, text=f"…or open  {self.relay.display_host}  and enter:", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 10)).pack()
        code_lbl = tk.Label(body, text="……", bg=PANEL, fg=FG, font=("Consolas", 34, "bold"))
        code_lbl.pack(pady=(4, 0))
        exp_lbl = tk.Label(body, text="getting a code…", bg=PANEL, fg=MUTED, font=("Segoe UI", 9))
        exp_lbl.pack()
        tk.Label(body, text="Tip: after it opens, use Share → Add to Home Screen.", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).pack(pady=(14, 0))

        btns = tk.Frame(body, bg=PANEL)
        btns.pack(pady=(16, 0))
        ttk.Button(btns, text="Copy link", command=lambda: (self.root.clipboard_clear(),
                   self.root.clipboard_append(self.relay.phone_url))).pack(side="left")
        ttk.Button(btns, text="Unpair all phones", command=lambda: (win.destroy(), self.unpair_phones())
                   ).pack(side="left", padx=8)
        ttk.Button(btns, text="Done", command=win.destroy).pack(side="left")

        state = {"left": 0}
        self.pair_code_label = code_lbl  # for tests

        def countdown():
            if not win.winfo_exists():
                return
            if state["left"] <= 0:
                code_lbl.configure(text="……")
                exp_lbl.configure(text="code expired — reopen this window for a new one")
                return
            exp_lbl.configure(text=f"code expires in {state['left'] // 60}:{state['left'] % 60:02d}")
            state["left"] -= 1
            win.after(1000, countdown)

        def got(res, err):
            if not win.winfo_exists():
                return
            if err:
                code_lbl.configure(text="—")
                exp_lbl.configure(text=f"couldn't get a code ({err}); the QR code still works")
                return
            c = res["code"]
            code_lbl.configure(text=f"{c[:3]} {c[3:]}")
            state["left"] = int(res.get("expiresIn", 600))
            countdown()

        def fetch():
            try:
                res = self.relay.create_pair_code()
                self.root.after(0, got, res, None)
            except Exception as ex:
                self.root.after(0, got, None, ex)

        threading.Thread(target=fetch, daemon=True).start()
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + 40
        win.geometry(f"+{max(0, x)}+{max(0, y)}")

    def unpair_phones(self):
        if not messagebox.askyesno("Unpair all phones", "Disconnect every paired phone or tablet?\n"
                                   "They'll need to pair again."):
            return
        self.cfg["relay_phone_key"] = secrets.token_urlsafe(18)
        self.save_config()
        if self.relay is not None:
            self.relay.set_phone_key(self.cfg["relay_phone_key"])
        self.set_status("All phones unpaired.")

    # ---- LAN remote
    def remote_state(self):
        return {"clips": [{"id": c["id"], "name": c["name"]} for c in list(self.cfg["clips"])],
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
                                       self.remote_state, self.play, self.engine.stop_all,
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
                self.toggle_settings()
        else:
            self.set_status(f"Sending to: {self.cfg['mic_output']}")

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
        paths = filedialog.askopenfilenames(
            title="Add sounds", filetypes=[("Audio", " ".join("*" + x for x in AUDIO_EXTS)), ("All files", "*.*")])
        if not paths:
            return
        os.makedirs(SOUNDS_DIR, exist_ok=True)
        added, long_ids = 0, []
        for src in paths:
            try:
                info = sf.info(src)
            except Exception:
                messagebox.showerror("Unsupported file", f"Can't read {os.path.basename(src)}.\n"
                                     "Use WAV, MP3, OGG, FLAC or OPUS.")
                continue
            dest = os.path.join(SOUNDS_DIR, os.path.basename(src))
            if os.path.abspath(src) != os.path.abspath(dest):
                base, ext = os.path.splitext(dest)
                i = 1
                while os.path.exists(dest):
                    dest = f"{base} ({i}){ext}"
                    i += 1
                shutil.copy2(src, dest)
            cid = uuid.uuid4().hex[:8]
            self.cfg["clips"].append({
                "id": cid,
                "name": os.path.splitext(os.path.basename(src))[0],
                "path": os.path.relpath(dest, APP_DIR),
                "hotkey": "", "volume": 1.0,
            })
            if info.duration > LONG_CLIP_SECONDS:
                long_ids.append(cid)
            added += 1
        self.save_config()
        self.render_clips()
        self.set_status(f"Added {added} sound(s).")
        for cid in long_ids:  # one at a time; each waits for its window to close
            self.trim(cid, wait=True)
        threading.Thread(target=self.engine.preload,
                         args=([self.abs(c["path"]) for c in self.cfg["clips"]],), daemon=True).start()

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

    def render_clips(self):
        for w in self.grid.winfo_children():
            w.destroy()
        self.tiles = {}
        for i in range(self.COLS):
            self.grid.columnconfigure(i, weight=1, uniform="col")
        clips = self.cfg["clips"]
        if not clips:
            tk.Label(self.grid, text="No sounds yet — click “+ Add sounds”.\n"
                     "Right-click a sound to trim it, rename it, set a hotkey, or change its volume.",
                     bg=BG, fg=MUTED, font=("Segoe UI", 11), justify="center").grid(
                row=0, column=0, columnspan=self.COLS, pady=80)
        for n, c in enumerate(clips):
            tile = tk.Frame(self.grid, bg=TILE, cursor="hand2", height=86)
            tile.grid(row=n // self.COLS, column=n % self.COLS, sticky="nsew", padx=5, pady=5)
            tile.grid_propagate(False)
            tile.pack_propagate(False)
            name = tk.Label(tile, text=c["name"], bg=TILE, fg=FG, font=("Segoe UI Semibold", 11),
                            wraplength=150, justify="center")
            name.pack(expand=True, fill="both", padx=8, pady=(8, 0))
            hk = tk.Label(tile, text=c["hotkey"] or " ", bg=TILE, fg=MUTED, font=("Segoe UI", 9))
            hk.pack(pady=(0, 6))
            for w in (tile, name, hk):
                w.bind("<Button-1>", lambda e, cid=c["id"]: self.play(cid))
                w.bind("<Button-3>", lambda e, cid=c["id"]: self.clip_menu(e, cid))
                w.bind("<Enter>", lambda e, cid=c["id"]: self._hover(cid, True))
                w.bind("<Leave>", lambda e, cid=c["id"]: self._hover(cid, False))
            self.tiles[c["id"]] = {"widgets": (tile, name, hk), "hover": False, "playing": False}
        self.stop_hk_btn.configure(text=f"Stop hotkey: {self.cfg['stop_hotkey'] or 'none'}")

    def _paint(self, cid):
        t = self.tiles.get(cid)
        if not t:
            return
        color = TILE_PLAYING if t["playing"] else (TILE_HOVER if t["hover"] else TILE)
        for w in t["widgets"]:
            w.configure(bg=color)

    def _hover(self, cid, on):
        if cid in self.tiles:
            self.tiles[cid]["hover"] = on
            self._paint(cid)

    def _tick(self):
        playing = self.engine.playing_ids()
        for cid, t in self.tiles.items():
            p = cid in playing
            if p != t["playing"]:
                t["playing"] = p
                self._paint(cid)
        self.root.after(80, self._tick)

    def clip_menu(self, event, cid):
        m = tk.Menu(self.root, tearoff=0, bg=PANEL, fg=FG, activebackground=TILE_HOVER, activeforeground=FG)
        m.add_command(label="Play", command=lambda: self.play(cid))
        m.add_command(label="Stop", command=lambda: self.engine.stop(cid))
        m.add_separator()
        m.add_command(label="Rename…", command=lambda: self.rename(cid))
        m.add_command(label="Trim…", command=lambda: self.trim(cid))
        if self.clip(cid).get("source"):
            m.add_command(label="Undo trim (use full recording)", command=lambda: self.untrim(cid))
        m.add_command(label="Set hotkey…", command=lambda: self.set_hotkey(cid))
        m.add_command(label="Clear hotkey", command=lambda: self._assign_hotkey(cid, ""))
        m.add_command(label="Volume…", command=lambda: self.set_volume(cid))
        m.add_separator()
        m.add_command(label="Move left", command=lambda: self.move(cid, -1))
        m.add_command(label="Move right", command=lambda: self.move(cid, 1))
        m.add_separator()
        m.add_command(label="Remove", command=lambda: self.remove(cid))
        m.tk_popup(event.x_root, event.y_root)

    def rename(self, cid):
        c = self.clip(cid)
        new = simpledialog.askstring("Rename", "Name:", initialvalue=c["name"], parent=self.root)
        if new and new.strip():
            c["name"] = new.strip()
            self.save_config()
            self.render_clips()

    def set_volume(self, cid):
        c = self.clip(cid)
        v = simpledialog.askinteger("Clip volume", f"Volume for “{c['name']}” (0–200%):",
                                    initialvalue=int(round(c.get("volume", 1.0) * 100)),
                                    minvalue=0, maxvalue=200, parent=self.root)
        if v is not None:
            c["volume"] = v / 100
            self.save_config()

    def move(self, cid, d):
        clips = self.cfg["clips"]
        i = next(i for i, c in enumerate(clips) if c["id"] == cid)
        j = i + d
        if 0 <= j < len(clips):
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
        tk.Label(win, text="Press the key combination…\n(Esc to cancel)", bg=PANEL, fg=FG,
                 font=("Segoe UI", 11), padx=30, pady=24).pack()
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_height()) // 3
        win.geometry(f"+{x}+{y}")
        keyboard.unhook_all_hotkeys()  # so the capture doesn't fire existing ones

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
        try:
            keyboard.unhook_all_hotkeys()
        except Exception:
            pass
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


def main():
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
        # own taskbar identity, so Windows shows our icon instead of Python's
        windll.shell32.SetCurrentProcessExplicitAppUserModelID("soundboard.app")
    except Exception:
        pass
    root = tk.Tk()
    ico = os.path.join(APP_DIR, "soundboard.ico")
    if os.path.exists(ico):
        try:
            root.iconbitmap(default=ico)
        except Exception:
            pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
