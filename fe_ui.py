"""Shared theme, image viewer and background tasks for FEPortMaker."""
from __future__ import annotations

import math
import os
import queue
import sys
import threading
import time
import traceback
import tkinter as tk
from tkinter import ttk

import numpy as np
from PIL import Image, ImageTk

from fe_paths import ERROR_LOG


def log_error(text: str) -> None:
    """Append a timestamped entry to error.log (never raises)."""
    try:
        os.makedirs(os.path.dirname(ERROR_LOG), exist_ok=True)
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n{text}\n")
    except Exception:
        pass


BG = "#1b1c20"
PANEL = "#24262b"
FIELD = "#30333a"
HOVER = "#3a3e47"
BORDER = "#3a3d45"
FG = "#e6e6e6"
MUTED = "#9aa0a6"
ACCENT = "#4ea1ff"
CANVAS_BG = "#16171a"
CHECK_A = (58, 60, 66)
CHECK_B = (44, 46, 51)
MONO = ("monospace" if sys.platform == "linux" else "Consolas", 10)


def bind_wheel(widget, callback):
    """Pass the pointer event and a signed scroll step (+1 for wheel up)."""
    widget.bind("<MouseWheel>", lambda e: callback(e, 1 if e.delta > 0 else -1))
    if widget.tk.call("tk", "windowingsystem") == "x11":
        widget.bind("<Button-4>", lambda e: callback(e, 1))
        widget.bind("<Button-5>", lambda e: callback(e, -1))


def hex_of(c) -> str:
    return "#%02x%02x%02x" % (int(c[0]), int(c[1]), int(c[2]))


def ensure_rgba(a: np.ndarray) -> np.ndarray:
    a = np.asarray(a)
    if a.ndim == 3 and a.shape[2] == 4:
        return np.ascontiguousarray(a, dtype=np.uint8)
    if a.ndim == 2:
        a = np.dstack([a, a, a])
    alpha = np.full(a.shape[:2] + (1,), 255, np.uint8)
    return np.ascontiguousarray(np.concatenate([a[..., :3].astype(np.uint8), alpha], 2))


def apply_dark_theme(r: tk.Misc) -> None:
    """Apply the dark clam ttk theme used by all three tabs."""
    r.configure(bg=BG)
    if sys.platform == "linux" and r.winfo_screenheight() <= 800:
        # Keep the three-column workspace usable on the Deck's 1280x800 display.
        r.tk.call("tk", "scaling", min(1.3, float(r.tk.call("tk", "scaling"))))
        r.tk.call("font", "configure", "TkDefaultFont", "-size", 9)
    s = ttk.Style(r)
    s.theme_use("clam")
    s.configure(".", background=PANEL, foreground=FG, fieldbackground=FIELD, bordercolor=BORDER,
                lightcolor=PANEL, darkcolor=PANEL, troughcolor=FIELD, focuscolor=ACCENT,
                selectbackground=ACCENT, selectforeground="#ffffff", insertcolor=FG, arrowcolor=FG)
    s.map(".", foreground=[("disabled", "#6b6f76")])
    s.configure("TFrame", background=PANEL)
    s.configure("Bar.TFrame", background=BG)
    s.configure("TLabel", background=PANEL, foreground=FG)
    s.configure("Bar.TLabel", background=BG, foreground=FG)
    s.configure("Status.TLabel", background=BG, foreground=MUTED)
    s.configure("Header.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 9, "bold"))
    s.configure("Title.TLabel", background=PANEL, foreground=FG, font=("Segoe UI", 11, "bold"))
    s.configure("TButton", background=FIELD, foreground=FG, padding=(8, 3), bordercolor=BORDER)
    s.map("TButton", background=[("pressed", ACCENT), ("active", HOVER), ("disabled", PANEL)])
    s.configure("Accent.TButton", background="#2f6fbf")
    s.map("Accent.TButton", background=[("pressed", ACCENT), ("active", "#3b82d9")])
    s.configure("Toolbutton", background=FIELD, foreground=FG, padding=(8, 3))
    s.map("Toolbutton", background=[("selected", "#6b4fd8"), ("active", HOVER)])
    s.configure("TCombobox", fieldbackground=FIELD, background=FIELD, foreground=FG, arrowcolor=FG)
    s.map("TCombobox", fieldbackground=[("readonly", FIELD), ("disabled", PANEL)],
          foreground=[("readonly", FG)], selectbackground=[("readonly", FIELD)],
          selectforeground=[("readonly", FG)], background=[("active", HOVER)])
    s.configure("TSpinbox", fieldbackground=FIELD, background=FIELD, foreground=FG, arrowcolor=FG)
    s.map("TSpinbox", fieldbackground=[("disabled", PANEL)], background=[("active", HOVER)])
    s.configure("TCheckbutton", background=PANEL, foreground=FG)
    s.map("TCheckbutton", background=[("active", PANEL)],
          indicatorbackground=[("selected", ACCENT), ("!selected", FIELD)])
    s.configure("TLabelframe", background=PANEL, bordercolor=BORDER)
    s.configure("TLabelframe.Label", background=PANEL, foreground=MUTED)
    s.configure("Horizontal.TScale", background=FIELD, troughcolor=BG)
    s.configure("Vertical.TScrollbar", background=FIELD, troughcolor=PANEL, arrowcolor=FG)
    s.configure("TPanedwindow", background=BG)
    s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=FIELD)
    s.configure("TSeparator", background=BORDER)
    for opt, val in (("background", FIELD), ("foreground", FG), ("selectBackground", ACCENT),
                     ("selectForeground", "#ffffff")):
        r.option_add(f"*TCombobox*Listbox.{opt}", val)


class Worker:
    """Runs callables on daemon threads; delivers results on the Tk thread via polling."""

    def __init__(self, root: tk.Misc, on_error):
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.active = 0
        self.on_error = on_error
        self.after_callback = None  # called after each delivered result
        self.root.after(30, self._poll)

    def submit(self, fn, on_done, on_error=None) -> None:
        self.active += 1

        def run():
            try:
                self.q.put((on_done, fn(), None, on_error))
            except BaseException as e:  # delivered to the Tk thread
                self.q.put((None, None, (e, traceback.format_exc()), on_error))

        threading.Thread(target=run, daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                on_done, res, err, on_error = self.q.get_nowait()
                self.active -= 1
                try:
                    if err is None:
                        on_done(res)
                    elif on_error is not None:
                        on_error(err)
                    else:
                        self.on_error(err)
                except Exception:
                    self.root.report_callback_exception(*sys.exc_info())
                if self.after_callback is not None:
                    self.after_callback()
        except queue.Empty:
            pass
        try:
            self.root.after(30, self._poll)
        except tk.TclError:
            pass


# --------------------------------------------------------------------------
# ZoomView
# --------------------------------------------------------------------------
class ZoomView(ttk.Frame):
    """Canvas showing an RGBA array with zoom-at-cursor, panning and a checkerboard."""

    LEVELS = [1 / 16, 1 / 12, 1 / 8, 1 / 6, 1 / 4, 1 / 3, 1 / 2, 2 / 3, 1, 1.5, 2, 3, 4, 5, 6, 8,
              10, 12, 16, 20, 24, 32, 40, 48, 64]

    def __init__(self, master, app, title: str):
        super().__init__(master)
        self.app = app
        self.title_var = tk.StringVar(value=title)
        ttk.Label(self, textvariable=self.title_var, style="Header.TLabel").pack(side="top", anchor="w", padx=4, pady=(2, 2))
        self.canvas = tk.Canvas(self, bg=CANVAS_BG, highlightthickness=1, highlightbackground=BORDER,
                                highlightcolor=ACCENT, cursor="crosshair")
        self.canvas.pack(side="top", fill="both", expand=True)
        self.arr: np.ndarray | None = None
        self.zoom = 1.0
        self.ox = 0.0  # image x at canvas left edge
        self.oy = 0.0
        self._photo = None
        self._pan_start = None
        self._need_fit = False
        self._render_pending = False
        self._placed = None  # (x0, y0, xmap, ymap, sx0, sy0) of the last render
        self.placeholder = "Open an image (Ctrl+O)"
        c = self.canvas
        c.bind("<Configure>", self._on_configure)
        bind_wheel(c, self._wheel_step)
        for b in ("2", "3"):
            c.bind(f"<ButtonPress-{b}>", self._pan_begin)
            c.bind(f"<B{b}-Motion>", self._pan_move)
            c.bind(f"<ButtonRelease-{b}>", self._pan_end)
        c.bind("<ButtonPress-1>", self._left_press)
        c.bind("<B1-Motion>", self._left_motion)
        c.bind("<ButtonRelease-1>", self._pan_end)
        c.bind("<Motion>", self._on_motion)
        c.bind("<Leave>", lambda e: self.app.on_hover(self, None, None))

    # ---- public ----
    def set_image(self, arr: np.ndarray | None, fit: bool = False) -> None:
        old = None if self.arr is None else self.arr.shape[:2]
        self.arr = arr
        if arr is not None and (fit or old != arr.shape[:2]):
            self.fit()
        else:
            self.request_render()

    def image_size(self):
        return None if self.arr is None else self.arr.shape[:2]

    def fit(self, notify: bool = True) -> None:
        if self.arr is None:
            self.request_render()
            return
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if cw < 4 or ch < 4:
            self._need_fit = True
            return
        self._need_fit = False
        h, w = self.arr.shape[:2]
        z = min(cw / w, ch / h) * 0.96
        if z >= 1:
            z = float(math.floor(z))
        self.zoom = max(self.LEVELS[0], min(self.LEVELS[-1], z))
        self.ox = (w - cw / self.zoom) / 2
        self.oy = (h - ch / self.zoom) / 2
        self.request_render()
        if notify:
            self.app.on_view_change(self)

    def copy_view(self, other: "ZoomView") -> None:
        self.zoom, self.ox, self.oy = other.zoom, other.ox, other.oy
        self._need_fit = False
        self.request_render()

    def canvas_to_image(self, sx: float, sy: float):
        """Image pixel under canvas point - exactly the pixel render() drew there."""
        p = self._placed
        if p is not None and self.arr is not None:
            x0, y0, xmap, ymap, sx0, sy0 = p
            cx, cy = int(math.floor(sx)) - sx0, int(math.floor(sy)) - sy0
            if 0 <= cx < len(xmap) and 0 <= cy < len(ymap):
                return x0 + int(xmap[cx]), y0 + int(ymap[cy])
        return int(math.floor(self.ox + sx / self.zoom)), int(math.floor(self.oy + sy / self.zoom))

    def request_render(self) -> None:
        if not self._render_pending:
            self._render_pending = True
            self.after_idle(self.render)

    def render(self) -> None:
        self._render_pending = False
        c = self.canvas
        c.delete("all")
        self._placed = None
        cw, ch = c.winfo_width(), c.winfo_height()
        if self.arr is None:
            c.create_text(cw // 2, ch // 2, text=self.placeholder, fill=MUTED, font=("Segoe UI", 11))
            self._photo = None
            return
        h, w = self.arr.shape[:2]
        z = self.zoom
        x0, y0 = max(0, int(math.floor(self.ox))), max(0, int(math.floor(self.oy)))
        x1, y1 = min(w, int(math.ceil(self.ox + cw / z))), min(h, int(math.ceil(self.oy + ch / z)))
        if x1 <= x0 or y1 <= y0:
            self._photo = None
            return
        sx0, sy0 = int(round((x0 - self.ox) * z)), int(round((y0 - self.oy) * z))
        sx1, sy1 = int(round((x1 - self.ox) * z)), int(round((y1 - self.oy) * z))
        tw, th = max(1, sx1 - sx0), max(1, sy1 - sy0)
        crop = self.arr[y0:y1, x0:x1]
        im = Image.fromarray(np.ascontiguousarray(crop), "RGBA").resize((tw, th), Image.NEAREST)
        if crop[..., 3].min() < 255:
            xs = (np.arange(tw) + sx0) // 8
            ys = (np.arange(th) + sy0) // 8
            m = ((ys[:, None] + xs[None, :]) & 1).astype(np.uint8)
            lut = np.array([CHECK_A + (255,), CHECK_B + (255,)], np.uint8)
            im = Image.alpha_composite(Image.fromarray(lut[m], "RGBA"), im)
        self._photo = ImageTk.PhotoImage(im.convert("RGB"))
        c.create_image(sx0, sy0, anchor="nw", image=self._photo)
        # record which source column/row PIL drew at each screen column/row
        xmap = np.asarray(Image.fromarray(np.arange(x1 - x0, dtype=np.int32)[None, :], "I")
                          .resize((tw, 1), Image.NEAREST))[0]
        ymap = np.asarray(Image.fromarray(np.arange(y1 - y0, dtype=np.int32)[None, :], "I")
                          .resize((th, 1), Image.NEAREST))[0]
        self._placed = (x0, y0, xmap, ymap, sx0, sy0)

    # ---- events ----
    def _on_configure(self, _e) -> None:
        if self._need_fit:
            self.fit()
        else:
            self.request_render()

    def _clamp(self) -> None:
        if self.arr is None:
            return
        h, w = self.arr.shape[:2]
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        m = 32 / self.zoom
        self.ox = min(max(self.ox, -cw / self.zoom + m), w - m)
        self.oy = min(max(self.oy, -ch / self.zoom + m), h - m)

    def _wheel_step(self, e, direction: int) -> None:
        if self.arr is None:
            return
        z = self.zoom
        if direction > 0:
            cands = [l for l in self.LEVELS if l > z * 1.001]
            nz = cands[0] if cands else z
        else:
            cands = [l for l in self.LEVELS if l < z / 1.001]
            nz = cands[-1] if cands else z
        if nz == z:
            return
        ix, iy = self.ox + e.x / z, self.oy + e.y / z
        self.zoom = nz
        self.ox, self.oy = ix - e.x / nz, iy - e.y / nz
        self._clamp()
        self.request_render()
        self.app.on_view_change(self)
        self._on_motion(e)

    def _pan_begin(self, e) -> None:
        self._pan_start = (e.x, e.y, self.ox, self.oy)
        self.canvas.configure(cursor="fleur")

    def _pan_move(self, e) -> None:
        if not self._pan_start:
            return
        x, y, ox, oy = self._pan_start
        self.ox = ox - (e.x - x) / self.zoom
        self.oy = oy - (e.y - y) / self.zoom
        self._clamp()
        self.request_render()
        self.app.on_view_change(self)

    def _pan_end(self, _e) -> None:
        self._pan_start = None
        self.canvas.configure(cursor="fleur" if self.app.space_down else "crosshair")

    def _left_press(self, e) -> None:
        self.canvas.focus_set()
        if self.app.space_down:
            self._pan_begin(e)
            return
        if self.arr is None:
            return
        ix, iy = self.canvas_to_image(e.x, e.y)
        h, w = self.arr.shape[:2]
        if 0 <= ix < w and 0 <= iy < h:
            self.app.on_pick(self, ix, iy, e.state)

    def _left_motion(self, e) -> None:
        if self._pan_start:
            self._pan_move(e)

    def _on_motion(self, e) -> None:
        if self.arr is None:
            return
        ix, iy = self.canvas_to_image(e.x, e.y)
        h, w = self.arr.shape[:2]
        if 0 <= ix < w and 0 <= iy < h:
            self.app.on_hover(self, ix, iy)
        else:
            self.app.on_hover(self, None, None)
