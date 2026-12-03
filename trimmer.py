"""Waveform trim editor: pick the part of a long recording you want as a clip.

Drag on the waveform to select, drag the white handles to adjust, scroll to zoom,
Space to preview. Saving exports only the selection (with short fades) to a WAV file,
so playback stays light and the original file is kept for re-trimming later.
"""
import threading
import time

import numpy as np
import sounddevice as sd
import soundfile as sf
import tkinter as tk
from tkinter import ttk

from theme import AMBER, BONE, CHASSIS, DUST, EDGE, PANEL, WELL, font, mix

BG, FG, MUTED = CHASSIS, BONE, DUST
WAVE_OFF, HANDLE, PLAYHEAD = mix(WELL, DUST, 0.45), BONE, AMBER
GRAB_PX = 8
MIN_SEL = 0.02  # seconds


def fmt(t):
    t = max(0.0, t)
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:06.3f}"


def parse(text):
    text = text.strip()
    if not text:
        raise ValueError
    if ":" in text:
        m, s = text.rsplit(":", 1)
        return int(m or 0) * 60 + float(s)
    return float(text)


def apply_fades(seg, sr, fade_in_ms, fade_out_ms):
    n = len(seg)
    a = min(n, int(sr * fade_in_ms / 1000))
    b = min(n, int(sr * fade_out_ms / 1000))
    if a > 1:
        seg[:a] *= np.linspace(0.0, 1.0, a, dtype=np.float32)[:, None]
    if b > 1:
        seg[n - b:] *= np.linspace(1.0, 0.0, b, dtype=np.float32)[:, None]
    return seg


class TrimDialog:
    def __init__(self, root, title, source, selection=None, fades=(5, 30), color=AMBER,
                 preview_device=None, preview_settings=None, on_save=None):
        self.root, self.source = root, source
        self.wave_on = color
        self.sel_bg = mix(WELL, color, 0.14)
        self.preview_device, self.preview_settings = preview_device, preview_settings
        self.on_save = on_save
        self.init_sel, self.init_fades = selection, fades
        self.data = None  # int16 (N, ch)
        self.sr = 1
        self.dur = 0.0
        self.sel = [0.0, 0.0]
        self.view = [0.0, 0.0]
        self.cols = None  # (x, mn, mx) for the current view
        self.drag = None
        self.cursor_t = None
        self.play_t0 = None
        self.play_range = None
        self.saved = False

        w = self.win = tk.Toplevel(root, bg=BG)
        w.title(f"Trim — {title}")
        w.transient(root)
        w.geometry("900x430")
        w.minsize(640, 380)
        w.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        w.grab_set()
        threading.Thread(target=self._load, daemon=True).start()

    # ------------------------------------------------------------------ layout
    def _build(self):
        w = self.win
        top = tk.Frame(w, bg=BG)
        top.pack(fill="x", padx=20, pady=(16, 8))
        tk.Label(top, text=self.win.title().replace("Trim — ", ""), bg=BG, fg=FG,
                 font=font(16, "semibold")).pack(anchor="w")
        tk.Label(top, text="Drag across the waveform to choose the part you want, then drag the handles to "
                           "fine-tune. Scroll to zoom. Space plays the selection.",
                 bg=BG, fg=MUTED, font=font(10), anchor="w", justify="left").pack(anchor="w", pady=(2, 0))

        self.cv = tk.Canvas(w, bg=WELL, height=190, highlightthickness=0, cursor="crosshair")
        self.cv.pack(fill="both", expand=True, padx=20, pady=(4, 0))
        self.ruler = tk.Canvas(w, bg=BG, height=20, highlightthickness=0)
        self.ruler.pack(fill="x", padx=20)
        self.ruler.bind("<Configure>", lambda e: self.data is not None and self._draw_ruler())
        self.hbar = ttk.Scrollbar(w, orient="horizontal", command=self._scroll)
        self.hbar.pack(fill="x", padx=20, pady=(2, 0))

        row = tk.Frame(w, bg=PANEL, padx=14, pady=10)
        row.pack(fill="x", padx=20, pady=(10, 0))
        self.start_var, self.end_var = tk.StringVar(), tk.StringVar()
        self.len_var = tk.StringVar(value="")
        for label, var, which in (("Start", self.start_var, 0), ("End", self.end_var, 1)):
            tk.Label(row, text=label, bg=PANEL, fg=FG, font=font(10)).pack(side="left")
            e = ttk.Entry(row, textvariable=var, width=10)
            e.pack(side="left", padx=(6, 16))
            e.bind("<Return>", lambda ev, i=which: self._entry_done(i))
            e.bind("<FocusOut>", lambda ev, i=which: self._entry_done(i))
        tk.Label(row, textvariable=self.len_var, bg=PANEL, fg=MUTED, font=font(10)).pack(side="left", padx=(6, 0))

        self.fi_var = tk.IntVar(value=int(self.init_fades[0]))
        self.fo_var = tk.IntVar(value=int(self.init_fades[1]))
        tk.Label(row, text="ms", bg=PANEL, fg=MUTED).pack(side="right")
        ttk.Spinbox(row, from_=0, to=5000, increment=10, width=6, textvariable=self.fo_var).pack(side="right", padx=4)
        tk.Label(row, text="Fade out", bg=PANEL, fg=FG, font=font(10)).pack(side="right", padx=(12, 0))
        tk.Label(row, text="ms", bg=PANEL, fg=MUTED).pack(side="right")
        ttk.Spinbox(row, from_=0, to=5000, increment=10, width=6, textvariable=self.fi_var).pack(side="right", padx=4)
        tk.Label(row, text="Fade in", bg=PANEL, fg=FG, font=font(10)).pack(side="right")

        bot = tk.Frame(w, bg=BG)
        bot.pack(fill="x", padx=20, pady=14)
        self.play_btn = ttk.Button(bot, text="▶ Play selection", command=self.toggle_play)
        self.play_btn.pack(side="left")
        ttk.Button(bot, text="Zoom to selection", style="Quiet.TButton", command=self.zoom_selection).pack(
            side="left", padx=(8, 0))
        ttk.Button(bot, text="Show all", style="Quiet.TButton", command=self.zoom_all).pack(side="left")
        ttk.Button(bot, text="Select all", style="Quiet.TButton", command=self.select_all).pack(side="left")
        ttk.Button(bot, text="Save clip", style="Primary.TButton", command=self.save).pack(side="right")
        ttk.Button(bot, text="Cancel", style="Quiet.TButton", command=self.close).pack(side="right", padx=8)

        self.cv.bind("<Configure>", lambda e: self.redraw(full=True))
        self.cv.bind("<ButtonPress-1>", self._press)
        self.cv.bind("<B1-Motion>", self._motion)
        self.cv.bind("<ButtonRelease-1>", self._release)
        self.cv.bind("<Motion>", self._hover)
        self.cv.bind("<MouseWheel>", self._wheel)
        self.win.bind("<space>", lambda e: (self.toggle_play(), "break")[1])
        self.win.bind("<Escape>", lambda e: self.close())

    # ------------------------------------------------------------------ loading
    def _load(self):
        try:
            data, sr = sf.read(self.source, dtype="int16", always_2d=True)
            if data.shape[1] > 2:
                data = data[:, :2]
            err = None
        except Exception as ex:
            data, sr, err = None, 1, ex
        self.root.after(0, self._loaded, data, sr, err)

    def _loaded(self, data, sr, err):
        if not self.win.winfo_exists():
            return
        if err is not None or data is None or not len(data):
            self.cv.delete("all")
            self.cv.create_text(20, 20, anchor="nw", fill="#e57373", font=font(11),
                                text=f"Couldn't read this file: {err or 'it has no audio'}")
            return
        self.data, self.sr = data, sr
        self.mono = data[:, 0] if data.shape[1] == 1 else (data[:, 0] // 2 + data[:, 1] // 2)
        self.dur = len(data) / sr
        s, e = self.init_sel or (0.0, self.dur)
        s = min(max(0.0, s), self.dur)
        e = min(max(s + MIN_SEL, e), self.dur)
        self.sel = [s, e]
        self.view = [0.0, self.dur]
        self.redraw(full=True)

    # ------------------------------------------------------------------ geometry
    def W(self):
        return max(10, self.cv.winfo_width())

    def H(self):
        return max(10, self.cv.winfo_height())

    def t2x(self, t):
        v0, v1 = self.view
        return (t - v0) / max(1e-9, v1 - v0) * self.W()

    def x2t(self, x):
        v0, v1 = self.view
        return min(max(v0 + x / self.W() * (v1 - v0), 0.0), self.dur)

    # ------------------------------------------------------------------ drawing
    def redraw(self, full=False):
        if self.data is None:
            if full:
                self.cv.delete("all")
                self.cv.create_text(self.W() / 2, self.H() / 2, text="Loading audio…", fill=MUTED,
                                    font=font(11))
            return
        if full:
            self._compute_columns()
            self._draw_ruler()
            v0, v1 = self.view
            self.hbar.set(v0 / self.dur, v1 / self.dur)
        self.cv.delete("all")
        W, H = self.W(), self.H()
        mid = H / 2
        xs, xe = self.t2x(self.sel[0]), self.t2x(self.sel[1])
        self.cv.create_rectangle(xs, 0, xe, H, fill=self.sel_bg, outline="")
        self.cv.create_line(0, mid, W, mid, fill=mix(WELL, DUST, 0.15))
        x, mn, mx = self.cols
        scale = (H / 2 - 6) / 32768.0
        self._poly(x, mn, mx, mid, scale, WAVE_OFF)
        inside = (x >= xs) & (x <= xe)
        if inside.any():
            self._poly(x[inside], mn[inside], mx[inside], mid, scale, self.wave_on)
        for hx in (xs, xe):
            self.cv.create_line(hx, 0, hx, H, fill=HANDLE, width=2)
            self.cv.create_rectangle(hx - 5, 0, hx + 5, 16, fill=HANDLE, outline="")
            self.cv.create_rectangle(hx - 5, H - 16, hx + 5, H, fill=HANDLE, outline="")
        self._draw_playhead()
        self.start_var.set(fmt(self.sel[0]))
        self.end_var.set(fmt(self.sel[1]))
        self.len_var.set(f"{self.sel[1] - self.sel[0]:.2f} s selected of {fmt(self.dur)}")

    def _poly(self, x, mn, mx, mid, scale, color):
        if len(x) == 0:
            return
        top = np.column_stack([x, mid - mx * scale]).ravel()
        bot = np.column_stack([x[::-1], mid - mn[::-1] * scale]).ravel()
        pts = np.concatenate([top, bot]).tolist()
        if len(pts) >= 6:
            self.cv.create_polygon(pts, fill=color, outline=color)

    def _compute_columns(self):
        W = self.W()
        v0, v1 = self.view
        i0, i1 = int(v0 * self.sr), max(int(v0 * self.sr) + 2, int(v1 * self.sr))
        seg = self.mono[i0:i1].astype(np.int32)
        n = len(seg)
        if n >= W * 2:
            edges = np.linspace(0, n, W + 1).astype(np.int64)[:-1]
            mx = np.maximum.reduceat(seg, edges)
            mn = np.minimum.reduceat(seg, edges)
            x = np.arange(W, dtype=np.float64)
        else:  # zoomed in past one sample per pixel: draw the samples themselves
            x = (np.arange(n) + i0) / self.sr
            x = (x - v0) / max(1e-9, v1 - v0) * W
            mn = mx = seg
        mx = np.maximum(mx, 1)  # keep silence visible as a thin line
        mn = np.minimum(mn, -1)
        self.cols = (x, mn.astype(np.float64), mx.astype(np.float64))

    def _draw_ruler(self):
        r = self.ruler
        r.delete("all")
        W = max(10, r.winfo_width())
        v0, v1 = self.view
        span = v1 - v0
        step = next((s for s in (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600)
                     if span / s <= 12), 1200)
        t = np.ceil(v0 / step) * step
        while t <= v1:
            x = (t - v0) / span * W
            r.create_line(x, 0, x, 5, fill=MUTED)
            label = fmt(t) if step < 1 else f"{int(t // 60)}:{int(t % 60):02d}"
            r.create_text(x + 3, 5, anchor="nw", text=label, fill=MUTED, font=font(8))
            t += step

    def _draw_playhead(self):
        self.cv.delete("playhead")
        t = self._play_pos() if self.play_t0 is not None else self.cursor_t
        if t is None or not (self.view[0] <= t <= self.view[1]):
            return
        x = self.t2x(t)
        self.cv.create_line(x, 0, x, self.H(), fill=PLAYHEAD, width=2, tags="playhead")

    # ------------------------------------------------------------------ view
    def _set_view(self, v0, v1):
        span = max(v1 - v0, min(0.05, self.dur))
        span = min(span, self.dur)
        v0 = min(max(0.0, v0), self.dur - span)
        self.view = [v0, v0 + span]
        self.redraw(full=True)

    def zoom_all(self):
        if self.data is not None:
            self._set_view(0.0, self.dur)

    def zoom_selection(self):
        if self.data is not None:
            s, e = self.sel
            pad = (e - s) * 0.08
            self._set_view(s - pad, e + pad)

    def select_all(self):
        if self.data is not None:
            self.sel = [0.0, self.dur]
            self.redraw()

    def _wheel(self, ev):
        if self.data is None:
            return
        t = self.x2t(ev.x)
        f = 0.8 if ev.delta > 0 else 1.25
        v0, v1 = self.view
        self._set_view(t - (t - v0) * f, t + (v1 - t) * f)

    def _scroll(self, *args):
        if self.data is None:
            return
        v0, v1 = self.view
        span = v1 - v0
        if args[0] == "moveto":
            v0 = float(args[1]) * self.dur
        elif args[0] == "scroll":
            v0 += int(args[1]) * span * (0.9 if args[2] == "pages" else 0.1)
        self._set_view(v0, v0 + span)

    # ------------------------------------------------------------------ mouse
    def _near(self, x):
        xs, xe = self.t2x(self.sel[0]), self.t2x(self.sel[1])
        ds, de = abs(x - xs), abs(x - xe)
        if min(ds, de) > GRAB_PX:
            return None
        return 0 if ds <= de else 1

    def _hover(self, ev):
        if self.data is not None and self.drag is None:
            self.cv.configure(cursor="sb_h_double_arrow" if self._near(ev.x) is not None else "crosshair")

    def _press(self, ev):
        if self.data is None:
            return
        self.win.focus_set()
        h = self._near(ev.x)
        if h is not None:
            self.drag = ("handle", h)
        else:
            self.drag = ("new", self.x2t(ev.x), list(self.sel), ev.x)

    def _motion(self, ev):
        if not self.drag:
            return
        t = self.x2t(ev.x)
        if self.drag[0] == "handle":
            h = self.drag[1]
            if h == 0:
                self.sel[0] = min(t, self.sel[1] - MIN_SEL)
            else:
                self.sel[1] = max(t, self.sel[0] + MIN_SEL)
            self.sel = [max(0.0, self.sel[0]), min(self.dur, self.sel[1])]
        else:
            a = self.drag[1]
            if abs(ev.x - self.drag[3]) < 3:
                return
            self.sel = [min(a, t), max(a, t)]
        self.redraw()

    def _release(self, ev):
        if self.drag and self.drag[0] == "new":
            if abs(ev.x - self.drag[3]) < 3:  # a click: restore selection, move the cursor
                self.sel = self.drag[2]
                self.cursor_t = self.x2t(ev.x)
            elif self.sel[1] - self.sel[0] < MIN_SEL:
                self.sel = self.drag[2]
            self.redraw()
        self.drag = None

    def _entry_done(self, which):
        if self.data is None:
            return
        var = self.start_var if which == 0 else self.end_var
        try:
            t = min(max(parse(var.get()), 0.0), self.dur)
        except ValueError:
            self.redraw()
            return
        if which == 0:
            self.sel[0] = min(t, self.sel[1] - MIN_SEL)
        else:
            self.sel[1] = max(t, self.sel[0] + MIN_SEL)
        self.redraw()

    # ------------------------------------------------------------------ audio
    def _fades(self):
        try:
            return max(0, int(self.fi_var.get())), max(0, int(self.fo_var.get()))
        except (tk.TclError, ValueError):
            return 0, 0

    def selection_audio(self, start=None):
        s = self.sel[0] if start is None else start
        i0, i1 = int(s * self.sr), int(self.sel[1] * self.sr)
        seg = self.data[i0:i1].astype(np.float32) / 32768.0
        fi, fo = self._fades()
        return apply_fades(seg, self.sr, fi if start is None else 0, fo)

    def _play_pos(self):
        start, end = self.play_range
        return start + (time.monotonic() - self.play_t0)

    def toggle_play(self):
        if self.data is None:
            return
        if self.play_t0 is not None:
            self.stop_preview()
            return
        start = self.sel[0]
        if self.cursor_t is not None and self.sel[0] < self.cursor_t < self.sel[1]:
            start = self.cursor_t  # play from the clicked point
        audio = self.selection_audio(None if start == self.sel[0] else start)
        try:
            sd.play(audio, self.sr, device=self.preview_device, extra_settings=self.preview_settings)
        except Exception:
            sd.play(audio, self.sr)  # fall back to the default output
        self.play_range = (start, self.sel[1])
        self.play_t0 = time.monotonic()
        self.play_btn.configure(text="■ Stop")
        self._tick()

    def _tick(self):
        if self.play_t0 is None or not self.win.winfo_exists():
            return
        if self._play_pos() >= self.play_range[1]:
            self.stop_preview()
            return
        self._draw_playhead()
        self.win.after(30, self._tick)

    def stop_preview(self):
        try:
            sd.stop()
        except Exception:
            pass
        self.play_t0 = None
        if self.win.winfo_exists():
            self.play_btn.configure(text="▶ Play selection")
            self._draw_playhead()

    # ------------------------------------------------------------------ finish
    def export(self, path):
        sf.write(path, self.selection_audio(), self.sr, subtype="PCM_16")

    def save(self):
        if self.data is None:
            return
        self.stop_preview()
        if self.on_save:
            self.on_save(self, tuple(self.sel), self._fades())
        self.saved = True
        self.close()

    def close(self):
        self.stop_preview()
        try:
            self.win.grab_release()
        except Exception:
            pass
        self.win.destroy()
