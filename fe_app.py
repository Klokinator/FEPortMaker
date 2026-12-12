"""FE Portrait Maker - desktop GUI.

Turns a square AI "fake pixel art" Fire Emblem (GBA) portrait render into a real
128x112 portrait insert with image colours or game ramps.

Workflow: open an image -> the tool downscales it on a fixed 128x128 grid, cuts
the bottom 16 rows, guesses the hair/skin/eyes/clothing regions and samples
their colours -> refine by clicking regions role by role and choosing
other ramps -> save a GBA or custom-engine PNG.

Run:  python fe_app.py [image_path]

The window has three tabs, in workflow order: Portrait Maker (nb3_tab.py - optional Nano
Banana 3 editing, needs a paid Gemini API key), Sprite Cleaner (FEApp below) and Preview
(fe_preview.py - animated blink / talk preview of the result).
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
import time
import traceback
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from fe_paths import CONFIG_DIR, ERROR_LOG

try:
    import numpy as np
    from PIL import Image, ImageTk

    from fe_help import show_guide
    from fe_ui import (ACCENT, BG, BORDER, CANVAS_BG, FG, FIELD, HOVER, MONO, MUTED, PANEL, Worker, ZoomView,
                       apply_dark_theme, bind_wheel, ensure_rgba, hex_of, log_error)
    import fe_image
    import fe_colours
    import fe_dnd
    import fe_library
    import fe_portrait
    import fe_preview
except Exception:  # pragma: no cover - startup failure path (pythonw has no console)
    _tb = traceback.format_exc()
    try:
        os.makedirs(os.path.dirname(ERROR_LOG), exist_ok=True)
        with open(ERROR_LOG, "a", encoding="utf-8") as _f:
            _f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} (fe_app) =====\n{_tb}\n")
    except Exception:
        pass
    try:
        _r = tk.Tk()
        _r.withdraw()
        messagebox.showerror("FE Portrait Maker", "Failed to start:\n\n" + _tb[-1500:]
                             + "\n\nSee error.log for details.")
        _r.destroy()
    except Exception:
        pass
    raise

APP_TITLE = "FE Portrait Maker v0.96.0"
SETTINGS_PATH = os.path.join(CONFIG_DIR, "fe_settings.json")
IMG_TYPES = [("Images", "*.png *.jpg *.jpeg *.webp"), ("PNG", "*.png"), ("JPEG", "*.jpg *.jpeg"),
             ("WebP", "*.webp"), ("All files", "*.*")]
MAX_COLORS = fe_portrait.MAX_COLORS
OUT_W, OUT_H = fe_portrait.OUT_W, fe_portrait.OUT_H
SETS = [("elibe", "Elibe Colors"), ("magvel", "Magvel Colors")]
SET_LABEL = dict(SETS)
SET_KEY = {v: k for k, v in SETS}
SET_SHORT = {"elibe": "Elibe", "magvel": "Magvel"}
# reference-sheet portrait ids ("bladehair-r02-c13") -> label prefix
REF_SHORT = {"bladehair": "Blade hair", "bladeskin": "Blade skin"}
EXTRA_ROLES = [("cloth_c", "Cloth C", 2), ("metal", "Accent/Metal", 2), ("light", "Shared light", 1)]
ROLE_NOUN = {"hair": "hair", "skin": "skin", "eyes": "eyes", "cloth_a": "clothing A", "cloth_b": "clothing B",
             "cloth_c": "clothing C", "metal": "accent / metal", "light": "shared light (white highlights)"}
ROLE_TINT = {"hair": (255, 150, 30), "skin": (255, 90, 200), "eyes": (255, 30, 30), "cloth_a": (40, 130, 255),
             "cloth_b": (40, 230, 110), "cloth_c": (180, 80, 255), "metal": (0, 230, 230), "light": (255, 255, 90)}
TINT_CYCLE = [(255, 200, 0), (0, 200, 255), (255, 0, 140), (140, 255, 0)]
RAMP_ROW_H = 50
THUMB_W, THUMB_H = 48, 42
TEXT_CLASSES = ("Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox")


def _ctrl_or_alt(event):
    # On Windows Mod1 is Num Lock, and Alt uses a separate flag.
    return event.state & (0x0004 | (0x20000 if sys.platform == "win32" else 0x0008))

DEFAULT_SETTINGS = {
    "custom_engine": False,
    "last_dir": "",
    "save_dir": "",
    "geometry": "1440x880",
    "set_key": "elibe",
    "tolerance": 0.12,
    # Older releases saved auto_advance=True even if the user never chose it.
    "guided_role_selection": False,
    "show_all_masks": True,
    "tint": True,
    "show_original": False,
    "grid": True,
    "everywhere": True,
    "blade_refs": True,
    "tab": "",
}

def load_fe_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k, dv in DEFAULT_SETTINGS.items():
                v = data.get(k)
                if v is None:
                    continue
                if isinstance(dv, bool):
                    if isinstance(v, bool):
                        s[k] = v
                elif isinstance(dv, float) and isinstance(v, (int, float)) and not isinstance(v, bool):
                    s[k] = float(v)
                elif isinstance(dv, str) and isinstance(v, str):
                    s[k] = v
            if isinstance(data.get("preview"), dict):      # Preview tab options (validated there)
                s["preview"] = dict(data["preview"])
    except Exception:
        pass
    if s["set_key"] not in SET_LABEL:
        s["set_key"] = "elibe"
    s["tolerance"] = min(0.4, max(0.01, s["tolerance"]))
    return s


def save_fe_settings(s: dict) -> None:
    try:
        os.makedirs(os.path.dirname(SETTINGS_PATH), mode=0o700, exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
    except Exception:
        log_error("Could not save FE settings:\n" + traceback.format_exc())


def to_rgb(c) -> tuple[int, int, int]:
    """'#rrggbb' / 'rrggbb' / (r,g,b[,a]) -> (r,g,b)."""
    if isinstance(c, str):
        h = c.strip().lstrip("#")
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return int(c[0]), int(c[1]), int(c[2])


def ramp_label(ramp: dict) -> str:
    """'elibe-r03-c05' -> 'Elibe r3 c5'."""
    if ramp.get("source") in ("image", "custom") and ramp.get("label"):
        return str(ramp["label"])
    pid = str(ramp.get("portrait") or ramp.get("id") or "")
    m = re.match(r"([a-z]+)-r(\d+)-c(\d+)", pid)
    if m:
        pre = SET_SHORT.get(m.group(1)) or REF_SHORT.get(m.group(1)) or m.group(1).title()
        return f"{pre} r{int(m.group(2))} c{int(m.group(3))}"
    return pid or "?"


def role_tint(name: str, i: int) -> tuple[int, int, int]:
    return ROLE_TINT.get(name, TINT_CYCLE[i % len(TINT_CYCLE)])


# --------------------------------------------------------------------------
# ZoomView with optional pixel grid
# --------------------------------------------------------------------------
class GridZoomView(ZoomView):
    """ZoomView that draws pixel grid lines on small images at >= 6x zoom."""

    def __init__(self, master, app, title: str):
        super().__init__(master, app, title)
        self.show_grid = False

    def render(self) -> None:
        super().render()
        p = self._placed
        if not self.show_grid or p is None or self.arr is None or self.zoom < 6:
            return
        h, w = self.arr.shape[:2]
        if w > 512 or h > 512:
            return
        x0, y0, xmap, ymap, sx0, sy0 = p
        c = self.canvas
        top, bot = sy0, sy0 + len(ymap)
        left, right = sx0, sx0 + len(xmap)
        col = "#000000"
        # boundaries where the source column changes
        for i in np.nonzero(np.diff(xmap))[0]:
            x = sx0 + int(i) + 1
            c.create_line(x, top, x, bot, fill=col, stipple="gray50")
        for i in np.nonzero(np.diff(ymap))[0]:
            y = sy0 + int(i) + 1
            c.create_line(left, y, right, y, fill=col, stipple="gray50")


# --------------------------------------------------------------------------
# App
# --------------------------------------------------------------------------
class FEApp:
    """The Sprite Cleaner.  root is the main window (dialogs, title, geometry);
    parent is the frame the UI is built in (the root itself when standalone)."""

    def __init__(self, root: tk.Tk, path: str | None = None, parent: tk.Misc | None = None):
        self.root = root
        self.host = parent if parent is not None else root
        self.keys_active = lambda: True      # the tab shell narrows this to "my tab is showing"
        self.close_hooks: list = []          # called (before saving settings) when the window closes
        self.close_checks: list = []         # return False to cancel closing
        self.settings = load_fe_settings()
        self._last_err_box = 0.0
        root.report_callback_exception = self._report_exception
        root.title(APP_TITLE)
        root.geometry(self._fit_geometry(self.settings.get("geometry", "")))
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.minsize(min(1100, max(640, sw - 40)), min(680, max(480, sh - 80)))
        self.worker = Worker(root, self._task_error)
        self.worker.after_callback = self._busy_update

        # state
        self.lib = None
        self.project = None
        self.image_path: str | None = None
        self.source_palette = None
        self.original: np.ndarray | None = None
        self.result: np.ndarray | None = None
        self.load_gen = 0
        self.loading = False
        self.active: str | None = None
        self.confirmed: set[str] = set()
        self.matches: dict[str, list] = {}
        self.undo_stack: list = []
        self.redo_stack: list = []
        self.timings: dict = {}
        self.space_down = False
        self.note = ""
        self._progress_shown = False
        self._thumbs: dict = {}
        self._big_thumbs: dict = {}
        self._ramp_hover = -1
        self._tip = None
        self._orig_maps = None
        self._role_rows: dict = {}
        self._role_order: list[str] = []
        self.reference_path = lambda: ""     # the tab shell points this at the Portrait Maker's reference
        self._picker = None
        self._last_custom: dict[str, list] = {}   # role -> own colours it had before a library ramp

        try:  # small JSON, cached by fe_library; lets the outline row show before an image is open
            self.lib = fe_library.load_library()
        except Exception:
            log_error("load_library failed:\n" + traceback.format_exc())
        self._build_style()
        self._build_ui()
        self._bind_keys()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.refresh_all()
        if path:
            root.after(50, lambda: self.open_path(path))

    def _fit_geometry(self, geo: str) -> str:
        """Saved / default 'WxH[+X+Y]' clamped to the screen (minus taskbar room)."""
        m = re.fullmatch(r"(\d{3,5})x(\d{3,5})(?:([+-]-?\d+)([+-]-?\d+))?", geo or "")
        w, h = (int(m.group(1)), int(m.group(2))) if m else (1440, 880)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = max(640, min(w, sw - 40)), max(480, min(h, sh - 80))
        if m and m.group(3):
            x, y = int(m.group(3)), int(m.group(4))
            x = min(max(x, 0), max(0, sw - w))
            y = min(max(y, 0), max(0, sh - h - 40))
            return f"{w}x{h}+{x}+{y}"
        return f"{w}x{h}"

    def _ui_scale(self) -> float:
        """Tk scaling relative to 96 dpi (1.0 at 100 % Windows display scaling)."""
        try:
            return max(1.0, float(self.root.tk.call("tk", "scaling")) / (96.0 / 72.0))
        except Exception:
            return 1.0

    # ------------------------------------------------------------------ UI
    def _build_style(self) -> None:
        apply_dark_theme(self.root)
        s = ttk.Style(self.root)
        s.configure("TRadiobutton", background=PANEL, foreground=FG)
        s.map("TRadiobutton", background=[("active", PANEL)],
              indicatorbackground=[("selected", ACCENT), ("!selected", FIELD)])
        s.configure("Active.TRadiobutton", background=HOVER, foreground="#ffffff", font=("Segoe UI", 9, "bold"))
        s.map("Active.TRadiobutton", background=[("active", HOVER)])
        s.configure("Row.TFrame", background=PANEL)
        s.configure("ActiveRow.TFrame", background=HOVER)
        s.configure("Row.TLabel", background=PANEL, foreground=FG)
        s.configure("ActiveRow.TLabel", background=HOVER, foreground=FG)
        s.configure("RowMuted.TLabel", background=PANEL, foreground=MUTED)
        s.configure("ActiveRowMuted.TLabel", background=HOVER, foreground=MUTED)
        s.configure("Count.TLabel", background=PANEL, foreground=FG, font=("Segoe UI", 12, "bold"))
        s.configure("Step.TLabel", background=PANEL, foreground="#ffd479", font=("Segoe UI", 10, "bold"))
        s.configure("Small.TButton", padding=(2, 0), width=2)
        s.configure("Muted.TLabel", background=PANEL, foreground=MUTED)

    def _build_ui(self) -> None:
        r, st = self.host, self.settings
        # ---- toolbar ----
        tb = ttk.Frame(r, padding=(6, 5))
        tb.pack(side="top", fill="x")
        ttk.Button(tb, text="Help", command=self.show_help).pack(side="right")
        ttk.Button(tb, text="Fit (F)", command=self.fit_views, takefocus=False).pack(side="right", padx=4)
        ttk.Button(tb, text="Open…", command=self.open_dialog, takefocus=False).pack(side="left")
        ttk.Button(tb, text="Save PNG…", command=self.save_png_dialog, style="Accent.TButton",
                   takefocus=False).pack(side="left", padx=(4, 0))
        ttk.Button(tb, text="Save palette…", command=self.save_palette_dialog,
                   takefocus=False).pack(side="left", padx=(4, 0))
        ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=8)
        self.set_var = tk.StringVar(value=SET_LABEL[st["set_key"]])
        self.refs_var = tk.BooleanVar(value=bool(st.get("blade_refs", True)))
        self.colours_btn = ttk.Menubutton(tb, text="Colours", takefocus=False)
        cm = tk.Menu(self.colours_btn, tearoff=False, bg=FIELD, fg=FG, activebackground=ACCENT,
                     activeforeground="#ffffff")
        cm.add_command(label="Image Colors for every role",
                       command=lambda: self.use_image_colours(all_roles=True))
        cm.add_command(label="Game ramps for every role", command=lambda: self.use_game_ramps(all_roles=True))
        cm.add_separator()
        cm.add_command(label="Pick colours for the active role…  (P)", command=self.open_picker)
        self.colours_btn["menu"] = cm
        self.colours_btn.pack(side="left", padx=(8, 0))
        ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=8)
        self.guess_btn = ttk.Button(tb, text="Auto-guess again", command=self.auto_guess_again,
                                    takefocus=False)
        self.guess_btn.pack(side="left")
        self.undo_btn = ttk.Button(tb, text="Undo", command=self.undo, takefocus=False)
        self.undo_btn.pack(side="left", padx=(8, 0))
        self.redo_btn = ttk.Button(tb, text="Redo", command=self.redo, takefocus=False)
        self.redo_btn.pack(side="left", padx=(4, 0))
        # ---- status bar ----
        sb = ttk.Frame(r, style="Bar.TFrame", padding=(6, 3))
        sb.pack(side="bottom", fill="x")
        self.status_var = tk.StringVar(value="Open a square AI portrait render (Ctrl+O).")
        ttk.Label(sb, textvariable=self.status_var, style="Bar.TLabel").pack(side="left")
        self.progress = ttk.Progressbar(sb, mode="indeterminate", length=120)
        self.hover_var = tk.StringVar()
        ttk.Label(sb, textvariable=self.hover_var, style="Status.TLabel", font=MONO).pack(side="right")
        self.info_var = tk.StringVar()
        ttk.Label(sb, textvariable=self.info_var, style="Status.TLabel").pack(side="right", padx=(0, 16))

        # ---- body ----
        body = ttk.Frame(r, style="Bar.TFrame")
        body.pack(side="top", fill="both", expand=True)
        self.side_w = int(round((420 if sys.platform == "linux" else 380) * self._ui_scale()))
        side = ttk.Frame(body, padding=(8, 6), width=self.side_w)
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        views = ttk.Frame(body, style="Bar.TFrame")
        views.pack(side="left", fill="both", expand=True)
        views.columnconfigure(0, weight=1, uniform="v")
        views.columnconfigure(1, weight=1, uniform="v")
        views.rowconfigure(1, weight=1)
        vb = ttk.Frame(views, padding=(8, 3))
        vb.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.orig_var = tk.BooleanVar(value=False)
        self.left_mode = tk.StringVar(value="Live face")
        for mode in ("Live face", "Source", "Original"):
            ttk.Radiobutton(vb, text=mode, value=mode, variable=self.left_mode, style="Toolbutton",
                            command=self._switch_view, takefocus=False).pack(side="left", padx=1)
        ttk.Separator(vb, orient="vertical").pack(side="left", fill="y", padx=8)
        self.allmask_var = tk.BooleanVar(value=st["show_all_masks"])
        ttk.Checkbutton(vb, text="All masks", variable=self.allmask_var, takefocus=False,
                        command=self._show_masks).pack(side="left", padx=(8, 0))
        self.tint_var = tk.BooleanVar(value=st.get("tint", True))
        ttk.Checkbutton(vb, text="Tint regions", variable=self.tint_var, takefocus=False,
                        command=self._show_masks).pack(side="left", padx=(8, 0))
        self.grid_var = tk.BooleanVar(value=st["grid"])
        ttk.Checkbutton(vb, text="Grid (G)", variable=self.grid_var, takefocus=False,
                        command=self._on_grid).pack(side="left", padx=(8, 0))
        self.src_view = GridZoomView(views, self, "Downscaled 128×112")
        self.src_view.grid(row=1, column=0, sticky="nsew", padx=(6, 3), pady=(0, 4))
        self.src_view.grid_remove()
        self.live = fe_preview.LiveFace(views)
        self.live.grid(row=1, column=0, sticky="nsew", padx=(6, 3), pady=(0, 4))
        self.res_view = GridZoomView(views, self, "Result")
        self.res_view.grid(row=1, column=1, sticky="nsew", padx=(3, 6), pady=(0, 4))
        for v in (self.src_view, self.res_view):
            v.show_grid = bool(self.grid_var.get())

        self._build_side(side)

    def _build_side(self, side) -> None:
        # colour counter + full palette strip
        top = ttk.Frame(side)
        top.pack(side="top", fill="x")
        self.count_var = tk.StringVar(value="Colours used: 2 / 16")
        self.count_lbl = ttk.Label(top, textvariable=self.count_var, style="Count.TLabel")
        self.count_lbl.pack(side="left")
        self.custom_var = tk.BooleanVar(value=self.settings.get("custom_engine", False))
        self.custom_cb = ttk.Checkbutton(top, text="Custom Engine", variable=self.custom_var,
                                         takefocus=False, command=self.on_engine_change)
        self.custom_cb.pack(side="right")
        self.dup_var = tk.StringVar()
        ttk.Label(top, textvariable=self.dup_var, style="Muted.TLabel").pack(side="left", padx=6)
        self.pal_canvas = tk.Canvas(side, height=22, bg=PANEL, highlightthickness=0)
        self.pal_canvas.pack(side="top", fill="x", pady=(4, 6))
        self.source_warning = ttk.Label(side, foreground="#efb769", wraplength=self.side_w - 24)
        actions = ttk.Frame(side)
        self.palette_actions = actions
        actions.pack(fill="x", pady=(0, 6))
        self.original_btn = ttk.Button(actions, text="Use Original Palette", takefocus=False,
                                       command=self.toggle_original_palette)
        self.original_btn.pack(side="left", fill="x", expand=True)
        self.from_png_btn = ttk.Button(actions, text="From PNG…", takefocus=False,
                                       command=self.choose_palette_png)
        self.from_png_btn.pack(side="right", padx=(5, 0))
        self.palette_panel = ttk.Frame(side)
        self.palette_source = ttk.Label(self.palette_panel, style="Step.TLabel", wraplength=self.side_w - 24)
        self.palette_source.pack(anchor="w", pady=(6, 4))
        self.palette_note = ttk.Label(self.palette_panel, foreground="#efb769", wraplength=self.side_w - 24)
        self.palette_note.pack(anchor="w")
        self.palette_list = tk.Canvas(self.palette_panel, bg=PANEL, highlightthickness=0, width=1)
        self.palette_list.pack(fill="x", pady=8)
        self.palette_nav = ttk.Frame(self.palette_panel)
        self.palette_prev = ttk.Button(self.palette_nav, text="‹", width=3,
                                       command=lambda: self._palette_page(-1))
        self.palette_prev.pack(side="left")
        self.palette_range = ttk.Label(self.palette_nav)
        self.palette_range.pack(side="left", padx=10)
        self.palette_next = ttk.Button(self.palette_nav, text="›", width=3,
                                       command=lambda: self._palette_page(1))
        self.palette_next.pack(side="left")
        self.palette_offset = 0
        bind_wheel(self.palette_list, lambda e, step: self._palette_page(-step))
        ttk.Label(self.palette_panel, style="Muted.TLabel", wraplength=self.side_w - 24,
                  text="The edited pixels use the closest original colours. Slot 0 is reserved for "
                       "the background. Switch back to resume editing roles.").pack(anchor="w")
        self.role_panel = side = ttk.Frame(side)
        side.pack(fill="both", expand=True)
        options = ttk.Frame(side)
        options.pack(fill="x", pady=(0, 4))
        cb = ttk.Combobox(options, textvariable=self.set_var, values=[lbl for _, lbl in SETS],
                          state="readonly", width=15, takefocus=False)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: (self.on_set_change(), self._refocus()))
        self.refs_cb = ttk.Checkbutton(options, text="Blade's ramps", variable=self.refs_var, takefocus=False,
                                       command=lambda: (self.on_refs_change(), self._refocus()))
        self.refs_cb.pack(side="right")

        # fixed rows
        fixed = ttk.Frame(side)
        fixed.pack(side="top", fill="x")
        self.bg_sw = tk.Canvas(fixed, width=18, height=18, highlightthickness=1, highlightbackground=BORDER)
        self.bg_sw.grid(row=0, column=0, padx=(0, 6), pady=1)
        self.bg_var = tk.StringVar(value="Background  #A1C796  (index 0, fixed)")
        ttk.Label(fixed, textvariable=self.bg_var).grid(row=0, column=1, sticky="w")
        self.ol_sw = tk.Canvas(fixed, width=18, height=18, highlightthickness=1, highlightbackground=BORDER)
        self.ol_sw.grid(row=1, column=0, padx=(0, 6), pady=1)
        self.ol_var = tk.StringVar(value="Outline")
        ttk.Label(fixed, textvariable=self.ol_var).grid(row=1, column=1, sticky="w")

        ttk.Separator(side).pack(side="top", fill="x", pady=6)
        hdr = ttk.Frame(side)
        hdr.pack(side="top", fill="x")
        ttk.Label(hdr, text="ROLES", style="Header.TLabel").pack(side="left")
        ttk.Label(hdr, text="colours      ramp                mask px", style="Header.TLabel").pack(
            side="right")
        self.roles_frame = ttk.Frame(side)
        self.roles_frame.pack(side="top", fill="x", pady=(2, 2))
        self.active_var = tk.StringVar(value="")
        btns = ttk.Frame(side)
        btns.pack(side="top", fill="x", pady=(2, 0))
        self.add_btn = ttk.Menubutton(btns, text="Add role", takefocus=False)
        self.add_menu = tk.Menu(self.add_btn, tearoff=False, bg=FIELD, fg=FG, activebackground=ACCENT,
                                activeforeground="#ffffff")
        self.add_btn["menu"] = self.add_menu
        self.add_btn.pack(side="left")
        self.rm_btn = ttk.Button(btns, text="Remove role", command=self.remove_active_role, takefocus=False)
        self.rm_btn.pack(side="left", padx=4)
        self.adv_var = tk.BooleanVar(value=self.settings["guided_role_selection"])
        ttk.Checkbutton(btns, text="Auto-advance", variable=self.adv_var, takefocus=False,
                        command=self.refresh_step).pack(side="right")

        # guided step
        stepf = ttk.Frame(side)
        stepf.pack(side="top", fill="x", pady=(8, 0))
        self.step_var = tk.StringVar(value="")
        ttk.Label(stepf, textvariable=self.step_var, style="Step.TLabel", wraplength=self.side_w - 20,
                  justify="left").pack(side="top", anchor="w")
        tolf = ttk.Frame(side)
        tolf.pack(side="top", fill="x", pady=(4, 0))
        ttk.Label(tolf, text="Tolerance").pack(side="left")
        self.tol_var = tk.DoubleVar(value=self.settings["tolerance"])
        self.tol_lbl = ttk.Label(tolf, text="", width=5)
        self.tol_lbl.pack(side="right")
        ttk.Scale(tolf, from_=0.02, to=0.35, variable=self.tol_var, takefocus=False,
                  command=lambda _v: self.tol_lbl.configure(text=f"{self.tol_var.get():.2f}")).pack(
            side="left", fill="x", expand=True, padx=6)
        self.tol_lbl.configure(text=f"{self.tol_var.get():.2f}")
        self.every_var = tk.BooleanVar(value=self.settings["everywhere"])
        ttk.Checkbutton(side, text="Same colour in every frame (mini portrait, blink, mouth)",
                        variable=self.every_var, takefocus=False).pack(side="top", anchor="w", pady=(2, 0))
        recf = ttk.Frame(side)
        recf.pack(side="top", fill="x", pady=(2, 0))
        self.recolor_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(recf, text="Recolour mode (or Alt+click)", variable=self.recolor_var,
                        takefocus=False, command=self.refresh_step).pack(side="left")
        self.clear_rec_btn = ttk.Button(recf, text="Clear recolours", takefocus=False,
                                        command=self.clear_recolors)
        self.clear_rec_btn.pack(side="right")

        ttk.Separator(side).pack(side="top", fill="x", pady=6)
        self.ramps_hdr = tk.StringVar(value="MATCHING RAMPS")
        ttk.Label(side, textvariable=self.ramps_hdr, style="Header.TLabel").pack(side="top", anchor="w")
        ownf = ttk.Frame(side)
        ownf.pack(side="top", fill="x", pady=(2, 0))
        self.pick_btn = ttk.Button(ownf, text="Pick colours…", takefocus=False, command=self.open_picker)
        self.pick_btn.pack(side="left")
        self.img_btn = ttk.Button(ownf, text="Image Colors", takefocus=False,
                                  command=lambda: self.use_image_colours())
        self.img_btn.pack(side="left", padx=4)
        self.gba_btn = ttk.Button(ownf, text="Game ramp", takefocus=False, command=lambda: self.use_game_ramps())
        self.gba_btn.pack(side="left")
        rf = ttk.Frame(side)
        rf.pack(side="top", fill="both", expand=True, pady=(2, 0))
        self.ramp_canvas = tk.Canvas(rf, bg=CANVAS_BG, highlightthickness=1, highlightbackground=BORDER)
        sbar = ttk.Scrollbar(rf, orient="vertical", command=self.ramp_canvas.yview)
        self.ramp_canvas.configure(yscrollcommand=sbar.set)
        sbar.pack(side="right", fill="y")
        self.ramp_canvas.pack(side="left", fill="both", expand=True)
        rc = self.ramp_canvas
        rc.bind("<Button-1>", self._ramp_click)
        rc.bind("<Motion>", self._ramp_motion)
        rc.bind("<Leave>", lambda e: self._ramp_leave())
        bind_wheel(rc, lambda e, step: rc.yview_scroll(-step, "units"))
        rc.bind("<Configure>", lambda e: self.refresh_ramps())

    def _keys_ok(self) -> bool:
        """Shortcuts only act while this tool's tab is showing and no text field has focus
        (so typing a prompt in the other tab never toggles masks or undoes edits)."""
        try:
            if not self.keys_active():
                return False
            w = self.root.focus_get()
            if w is not None and w.winfo_toplevel() is not self.root:
                return False                      # a dialog / zoom window has focus
            return w is None or (w.winfo_viewable() and w.winfo_class() not in TEXT_CLASSES)
        except (KeyError, tk.TclError):           # focus in a combobox popdown etc.
            return False

    def _bind_keys(self) -> None:
        r = self.root

        def guard(fn, ctrl=False):
            def h(e):
                if not self._keys_ok() or (not ctrl and _ctrl_or_alt(e)):
                    return None
                fn(e)
                return "break" if ctrl else None
            return h

        for seq, fn in (("<Control-o>", self.open_dialog), ("<Control-O>", self.open_dialog),
                        ("<Control-s>", self.save_png_dialog), ("<Control-S>", self.save_png_dialog),
                        ("<Control-z>", self.undo), ("<Control-Z>", self.undo),
                        ("<Control-y>", self.redo), ("<Control-Y>", self.redo),
                        ("<Control-Shift-Z>", self.redo)):
            r.bind_all(seq, guard(lambda e, f=fn: f(), ctrl=True))
        toggles = (("g", self.grid_var, self._on_grid), ("m", self.allmask_var, self._show_masks),
                   ("t", self.tint_var, self._show_masks),
                   ("o", self.orig_var, self._on_show_original))
        for key, var, cmd in toggles:
            for k in (key, key.upper()):
                r.bind_all(f"<KeyPress-{k}>", guard(lambda e, v=var, c=cmd: (v.set(not v.get()), c())))
        for k in ("f", "F"):
            r.bind_all(f"<KeyPress-{k}>", guard(lambda e: self.fit_views()))
        for k in ("p", "P"):
            r.bind_all(f"<KeyPress-{k}>", guard(lambda e: self.open_picker()))
        r.bind_all("<KeyPress-question>", guard(lambda e: self.show_help()))
        r.bind_all("<KeyPress-Up>", guard(lambda e: self.step_role(-1)))
        r.bind_all("<KeyPress-Down>", guard(lambda e: self.step_role(1)))
        for i in range(1, 10):
            r.bind_all(f"<KeyPress-{i}>", guard(lambda e, i=i: self.select_role_index(i - 1)))
        r.bind_all("<KeyPress-space>", lambda e: self._space_press(e)
                   if self._keys_ok() and not _ctrl_or_alt(e) else None)
        r.bind_all("<KeyRelease-space>", self._space_release)
        # files dragged in from Explorer: anywhere on the image views opens the first image
        fe_dnd.enable_drop([self.src_view.canvas, self.res_view.canvas, self.live.canvas, self.host],
                           lambda paths: self.open_path(paths[0]), self._drop_highlight)

    def _drop_highlight(self, on: bool) -> None:
        for v in (self.src_view, self.res_view):
            try:
                v.canvas.configure(highlightthickness=3 if on else 1,
                                   highlightbackground=ACCENT if on else BORDER)
            except tk.TclError:
                pass

    def _refocus(self) -> None:
        try:
            self.res_view.canvas.focus_set()
        except tk.TclError:
            pass

    def _space_press(self, _e):
        if not self.space_down:
            self.space_down = True
            for v in (self.src_view, self.res_view):
                v.canvas.configure(cursor="fleur")
        return "break"

    def _space_release(self, _e):
        if self.space_down:
            self.space_down = False
            for v in (self.src_view, self.res_view):
                v.canvas.configure(cursor="crosshair")

    # ------------------------------------------------------------ errors / busy
    def _report_exception(self, exc, val, tb) -> None:
        log_error("".join(traceback.format_exception(exc, val, tb)))
        self.loading = False
        self._busy_update()
        now = time.time()
        if now - self._last_err_box > 2.0:
            self._last_err_box = now
            try:
                messagebox.showerror(APP_TITLE, f"Unexpected error:\n{val}\n\nDetails were written to error.log",
                                     parent=self.root)
            except Exception:
                pass

    def _task_error(self, err) -> None:
        exc, tb = err
        log_error(tb)
        self.loading = False
        self.status_var.set(f"Error: {exc}")
        self._busy_update()
        messagebox.showerror(APP_TITLE, f"{exc}\n\nDetails were written to error.log", parent=self.root)

    def _busy_update(self, force: bool = False) -> None:
        busy = force or self.worker.active > 0
        if busy and not self._progress_shown:
            self.progress.pack(side="left", padx=8)
            self.progress.start(12)
            self._progress_shown = True
            self.root.configure(cursor="watch")
        elif not busy and self._progress_shown:
            self.progress.stop()
            self.progress.pack_forget()
            self._progress_shown = False
            self.root.configure(cursor="")

    def is_ready(self) -> bool:
        """True when an image is loaded and no background work is running (used by tests)."""
        return self.project is not None and not self.loading and self.worker.active == 0

    def _can_edit(self) -> bool:
        if self.project is None:
            self.status_var.set("Open an image first (Ctrl+O).")
            return False
        if self.loading:
            self.status_var.set("Still working…")
            return False
        return True

    # ------------------------------------------------------------ project access
    def set_key(self) -> str:
        return SET_KEY.get(self.set_var.get(), "elibe")

    def role(self, name: str | None):
        if self.project is None or name is None:
            return None
        for r in self.project.roles:
            if r.name == name:
                return r
        return None

    def role_names(self) -> list[str]:
        return [] if self.project is None else [r.name for r in self.project.roles]

    def _ensure_active(self) -> None:
        names = self.role_names()
        if self.active not in names:
            self.active = names[0] if names else None
        self.active_var.set(self.active or "")

    # ------------------------------------------------------------ loading
    def open_dialog(self) -> None:
        d = self.settings.get("last_dir") or os.path.expanduser("~")
        path = filedialog.askopenfilename(parent=self.root, title="Open AI portrait render",
                                          filetypes=IMG_TYPES, initialdir=d if os.path.isdir(d) else None)
        if path:
            self.open_path(path)

    def open_path(self, path: str) -> None:
        path = os.path.abspath(path.strip().strip('"'))
        if not os.path.isfile(path):
            messagebox.showerror(APP_TITLE, f"File not found:\n{path}", parent=self.root)
            return
        self.settings["last_dir"] = os.path.dirname(path)
        self.load_gen += 1
        gen = self.load_gen
        set_key = self.set_key()
        use_refs = bool(self.refs_var.get())
        custom = self.custom_var.get()
        lib = self.lib

        def job():
            tm = {}
            t = time.perf_counter()
            src = ensure_rgba(fe_image.load_image(path))
            tm["load"] = time.perf_counter() - t
            t = time.perf_counter()
            lb = lib if lib is not None else fe_library.load_library()
            tm["library"] = time.perf_counter() - t
            t = time.perf_counter()
            proj = fe_portrait.PortraitProject(src, set_key=set_key, lib=lb, use_refs=use_refs)
            tm["downscale"] = time.perf_counter() - t
            t = time.perf_counter()
            # New cleaner projects start in Image Colors, including roles that
            # gain a region later. Re-guessing preserves explicit palette edits.
            for role in proj.roles:
                role.lock = "image"
            proj.auto_guess()
            proj.custom_engine = custom
            source_palette = self._automatic_palette(path, src)
            if custom:
                proj.original_palette = source_palette
            tm["auto-guess"] = time.perf_counter() - t
            t = time.perf_counter()
            res = proj.render()
            tm["render"] = time.perf_counter() - t
            return lb, src, proj, res, tm, source_palette

        def fail(err):
            if gen != self.load_gen:
                return
            self.loading = False
            self._busy_update()
            self._sync_toolbar_to_project()
            log_error(err[1])
            self.status_var.set("Could not open image.")
            messagebox.showerror(APP_TITLE, f"Could not open image:\n{path}\n\n{err[0]}", parent=self.root)

        self.loading = True
        self.status_var.set(f"Loading {os.path.basename(path)} - downscaling and guessing a palette…")
        self._busy_update(force=True)
        self.worker.submit(job, lambda res: self._on_loaded(gen, path, res), fail)

    def _on_loaded(self, gen: int, path: str, res) -> None:
        if gen != self.load_gen:
            return
        lib, src, proj, result, tm, self.source_palette = res
        self.loading = False
        self.lib = lib
        if not fe_library.ref_ramps(lib):          # data/ref_ramps.json missing
            self.refs_cb.state(["disabled"])
            self.refs_var.set(False)
        self.image_path = path
        self.original = src
        self.project = proj
        self.result = result
        self.timings = tm
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.matches.clear()
        self.confirmed.clear()
        self._last_custom.clear()            # picks belong to the previous portrait
        if proj.custom_engine != self.custom_var.get():
            proj.custom_engine = self.custom_var.get()
            proj.original_palette = self.source_palette if proj.custom_engine else None
            self.result = proj.render()
        try:
            if self._picker is not None and self._picker.winfo_exists():
                self._picker.destroy()
        except tk.TclError:
            pass
        self._picker = None
        self.active = None
        want = self.set_key()
        if want != proj.set_key:       # the game set was changed while the image was loading
            proj.set_game(want)
            self.result = proj.render()
        if bool(self.refs_var.get()) != proj.use_refs:     # same for the Blade's ramps toggle
            proj.set_use_refs(bool(self.refs_var.get()))
            self.result = proj.render()
        self._build_orig_maps()
        h, w = src.shape[:2]
        self.note = ""
        if w != h and (w, h) != (OUT_W, OUT_H):
            self.note = (f"Non-square input {w}×{h}: scaled to 128 wide, "
                         f"{'cropped' if round(h * 128 / w) >= OUT_H else 'padded'} to 112 tall from the top.")
        self.root.title(f"{APP_TITLE} - {os.path.basename(path)}")
        self._ensure_active()
        self.refresh_all(fit=True)
        tot = sum(v for v in tm.values())
        mode = "the original palette" if proj.original_palette else "Image Colors"
        msg = f"Loaded {os.path.basename(path)} with {mode} ({tot:.1f}s)."
        self.status_var.set(self.note + "  " + msg if self.note else msg)

    def _build_orig_maps(self) -> None:
        """Index maps original pixel -> small pixel (fixed grid: source width / 128 per cell)."""
        if self.original is None:
            self._orig_maps = None
            return
        h, w = self.original.shape[:2]
        f = fe_portrait.GRID / float(w)
        xs = np.minimum((np.arange(w) * f).astype(np.int64), OUT_W - 1)
        ys = (np.arange(h) * f).astype(np.int64)
        self._orig_maps = (xs, ys)

    def orig_to_small(self, ix: int, iy: int):
        if self._orig_maps is None:
            return None
        xs, ys = self._orig_maps
        if not (0 <= ix < len(xs) and 0 <= iy < len(ys)):
            return None
        x, y = int(xs[ix]), int(ys[iy])
        if y >= OUT_H:
            return None
        return x, y

    # ------------------------------------------------------------ undo
    def _snapshot(self):
        p = self.project
        return (p.set_key, copy.deepcopy(p.roles), set(self.confirmed), self.active,
                {k: m.copy() for k, m in p.recolor.items()}, p.use_refs, copy.deepcopy(p.frame_fix),
                p.original_palette, p.custom_engine)

    def _restore(self, snap) -> None:
        p = self.project
        (set_key, roles, confirmed, active, recolor, use_refs, frame_fix,
         p.original_palette, p.custom_engine) = snap
        self.custom_var.set(p.custom_engine)
        if p.set_key != set_key:
            p.set_game(set_key)
            self.set_var.set(SET_LABEL.get(set_key, self.set_var.get()))
        p.use_refs = use_refs          # roles (and their ramps) are restored just below
        self.refs_var.set(use_refs)
        p.roles = copy.deepcopy(roles)
        p.recolor = {k: m.copy() for k, m in recolor.items()}
        p.frame_fix = copy.deepcopy(frame_fix)
        self.confirmed = set(confirmed)
        self.active = active
        self.matches.clear()

    def push_undo(self) -> None:
        if self.project is None:
            return
        self.undo_stack.append(self._snapshot())
        del self.undo_stack[:-60]
        self.redo_stack.clear()

    def undo(self) -> None:
        if not self._can_edit() or not self.undo_stack:
            return
        self.redo_stack.append(self._snapshot())
        self._restore(self.undo_stack.pop())
        self._after_change("Undone.")

    def redo(self) -> None:
        if not self._can_edit() or not self.redo_stack:
            return
        self.undo_stack.append(self._snapshot())
        self._restore(self.redo_stack.pop())
        self._after_change("Redone.")

    # ------------------------------------------------------------ edits
    def _after_change(self, msg: str | None = None, t0: float | None = None) -> None:
        t = time.perf_counter()
        self.result = self.project.render()
        self.timings = {"render": time.perf_counter() - t}
        if t0 is not None:
            self.timings["edit"] = t - t0
        self._ensure_active()
        self.refresh_all()
        if msg:
            self.status_var.set(msg)

    def _sync_toolbar_to_project(self) -> None:
        """Apply toolbar choices made while a load was running (and then failed) to the
        project that is still open, so the checkbox / dropdown never disagree with it."""
        p = self.project
        if p is None:
            return
        changed = False
        self.custom_var.set(p.custom_engine)
        if self.set_key() != p.set_key:
            p.set_game(self.set_key())
            changed = True
        if bool(self.refs_var.get()) != p.use_refs:
            p.set_use_refs(bool(self.refs_var.get()))
            changed = True
        if changed:
            self.matches.clear()
            self.result = p.render()
            self.refresh_all()

    def on_refs_change(self) -> None:
        flag = bool(self.refs_var.get())
        self.settings["blade_refs"] = flag
        if self.project is None or self.project.use_refs == flag or self.loading:
            self.refresh_all()
            return
        t0 = time.perf_counter()
        self.push_undo()
        self.root.configure(cursor="watch")
        self.root.update_idletasks()
        try:
            self.project.set_use_refs(flag)
        finally:
            self.root.configure(cursor="")
        self.matches.clear()
        self._after_change("Blade's ramps included." if flag else "Blade's ramps hidden.", t0)

    def on_set_change(self) -> None:
        key = self.set_key()
        self.settings["set_key"] = key
        if self.project is None or self.project.set_key == key:
            self.refresh_all()
            return
        if self.loading:
            return                     # _on_loaded applies the dropdown's set to the new image
        t0 = time.perf_counter()
        self.push_undo()
        self.root.configure(cursor="watch")
        self.root.update_idletasks()
        try:
            self.project.set_game(key)
        finally:
            self.root.configure(cursor="")
        self.matches.clear()
        self._after_change(f"Updated the outline and game ramps to {SET_SHORT[key]}.", t0)

    @staticmethod
    def _source_path(path, shape):
        try:
            import nb3_tab
            linked = nb3_tab.original_portrait_path(path)
            if linked:
                return linked
        except ImportError:
            pass
        if shape[:2] in ((OUT_H, OUT_W), (OUT_W, OUT_W)):
            return path
        return None

    @classmethod
    def _automatic_palette(cls, path, src):
        source = cls._source_path(path, src.shape)
        # Also recognise a pixel-perfect enlargement of an existing sheet.
        # A noisy AI render should never become its own reference palette.
        h, w = src.shape[:2]
        scale = w // OUT_W
        if not source and scale > 1 and w == scale * OUT_W and h in (w, scale * OUT_H):
            tiles = src.reshape(h // scale, scale, OUT_W, scale, 4)
            if np.array_equal(tiles, np.broadcast_to(tiles[:, :1, :, :1], tiles.shape)):
                source = path
        if source:
            try:
                return fe_portrait.read_original_palette(source)
            except (OSError, ValueError):
                pass  # A missing or unsuitable source still allows manual selection.
        return None

    def on_engine_change(self) -> None:
        p = self.project
        custom = self.custom_var.get()
        if self.loading:
            return
        if p is None:
            self.refresh_palette_info()
            return
        if p.custom_engine == custom:
            return
        # On an untouched portrait this is a one-click way to keep its colours.
        # Once the user has edited roles, leave their selection in place.
        source = None
        if custom and not p.original_palette and not self.undo_stack:
            source = self.source_palette
        self.push_undo()
        p.custom_engine = custom
        if source:
            p.original_palette = source
        if custom:
            msg = ("Custom engine keeps the full source palette." if p.original_palette else
                   "Custom engine allows more role colours. Use Original Palette to match a source portrait.")
        else:
            msg = "GBA output uses 16 slots. Switch back to restore extra colours."
        self._after_change(msg)

    def toggle_original_palette(self) -> None:
        if not self._can_edit():
            return
        if self.project.original_palette:
            self.push_undo()
            self.project.original_palette = None
            self._after_change("Restored your role colours and region edits.")
            return
        if self.source_palette:
            self._apply_palette(self.source_palette)
            return
        path = self._source_path(self.image_path, self.original.shape)
        self.choose_palette_png(path)

    def choose_palette_png(self, path=None) -> None:
        if not self._can_edit():
            return
        if not path:
            path = filedialog.askopenfilename(parent=self.root, title="Choose the original portrait for its palette",
                                              filetypes=[("Portrait PNG", "*.png")])
        if not path:
            return
        try:
            palette = fe_portrait.read_original_palette(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Original palette", f"{exc}\n\nUse From PNG… to choose another portrait.",
                                 parent=self.root)
            return
        self._apply_palette(palette)

    def _apply_palette(self, palette):
        self.push_undo()
        self.project.original_palette = palette
        self._after_change(f"Using colours from {palette.name}.")

    def auto_guess_again(self) -> None:
        if not self._can_edit():
            return
        t0 = time.perf_counter()
        self.push_undo()
        self.project.auto_guess()
        self.matches.clear()
        self.confirmed.clear()
        self.active = None
        self._after_change("Auto-guessed every role again (Undo restores your regions).", t0)

    def select_role(self, name: str) -> None:
        if name not in self.role_names() or self.project.original_palette:
            return
        self.active = name
        self.active_var.set(name)
        self.refresh_roles()
        self.refresh_step()
        self.refresh_ramps()
        self.refresh_views()

    def select_role_index(self, i: int) -> None:
        names = self.role_names()
        if 0 <= i < len(names):
            self.select_role(names[i])

    def step_role(self, d: int) -> None:
        names = self.role_names()
        if not names:
            return
        i = names.index(self.active) if self.active in names else 0
        self.select_role(names[(i + d) % len(names)])

    def min_count(self, name: str) -> int:
        return 0 if name == "eyes" else 1

    def change_count(self, name: str, d: int) -> None:
        if not self._can_edit():
            return
        r = self.role(name)
        if r is None:
            return
        n = r.count + d
        if d > 0 and n > fe_portrait.MAX_RAMP:
            self.root.bell()
            self.status_var.set(f"{r.label} already has {r.count} colours: real FE ramps have at most "
                                f"{fe_portrait.MAX_RAMP} colours.")
            return
        limit = self.project.role_limit
        if n < self.min_count(name) or (d > 0 and self.project.used_slots() + d > limit):
            self.root.bell()
            if d > 0:
                self.status_var.set(f"All {limit} slots are allocated. Reduce another role or use Custom engine.")
            return
        t0 = time.perf_counter()
        self.push_undo()
        if not self.project.set_count(name, n):
            self.undo_stack.pop()
            self.root.bell()
            self.status_var.set(f"Cannot give {r.label} {n} colours (palette limit {limit}, "
                                f"longest real ramp {fe_portrait.MAX_RAMP}).")
            return
        self.matches.pop(name, None)
        self.active = name
        self._after_change(f"{r.label}: {n} colour{'s' if n != 1 else ''}.", t0)

    def add_role(self, name: str, label: str, count: int) -> None:
        if not self._can_edit() or name in self.role_names():
            return
        free = self.project.role_limit - self.project.used_slots()
        n = max(0, min(count, free))
        t0 = time.perf_counter()
        self.push_undo()
        try:
            use_image = all(r.lock == "image" for r in self.project.roles if r.count)
            self.project.add_role(name, label, n)
            if use_image:
                self.project.role(name).lock = "image"
        except Exception as e:  # contract allows refusing
            self.undo_stack.pop()
            self.root.bell()
            self.status_var.set(f"Could not add {label}: {e}")
            return
        self.active = name
        self.matches.pop(name, None)
        msg = f"Added {label} with {n} colour{'s' if n != 1 else ''}. Click it on the image."
        if n < count:
            msg += " (Palette full: lower another role and press + here.)"
        self._after_change(msg, t0)

    def remove_active_role(self) -> None:
        if not self._can_edit() or self.active is None:
            return
        r = self.role(self.active)
        if r is None:
            return
        t0 = time.perf_counter()
        self.push_undo()
        names = self.role_names()
        i = names.index(r.name)
        self.project.remove_role(r.name)
        self.confirmed.discard(r.name)
        self.matches.pop(r.name, None)
        rest = self.role_names()
        self.active = rest[min(i, len(rest) - 1)] if rest else None
        self._after_change(f"Removed {r.label}; its pixels now use the nearest palette colour.", t0)

    def apply_ramp(self, ramp: dict) -> None:
        if not self._can_edit() or self.active is None:
            return
        r = self.role(self.active)
        if r is None:
            return
        same = [to_rgb(c) for c in ramp.get("colors") or []] == [to_rgb(c) for c in (r.ramp or [])[: r.count]]
        if ramp.get("id") == r.ramp_id and (same or not ramp.get("lock")):
            return
        t0 = time.perf_counter()
        self.push_undo()
        if r.lock == "custom" and r.custom:
            self._last_custom[r.name] = list(r.custom)
        self.project.set_ramp(r.name, ramp)
        r = self.role(r.name)
        if r.lock == "image":
            msg = f"{r.label}: using this portrait's own colours (snapped to GBA 15-bit)."
        elif r.lock == "custom":
            msg = f"{r.label}: using your colours."
        else:
            msg = f"{r.label}: using {ramp_label(ramp)} ramp."
        self._after_change(msg, t0)

    # ------------------------------------------------------------ own colours
    def _roles_for(self, all_roles: bool) -> list:
        if all_roles:
            return [r for r in self.project.roles if r.count > 0]
        r = self.role(self.active)
        return [r] if r is not None and r.count > 0 else []

    def use_image_colours(self, all_roles: bool = False) -> None:
        """The role's (or every role's) own colours from this portrait."""
        if not self._can_edit():
            return
        roles = [r for r in self._roles_for(all_roles) if r.mask is not None and r.mask.any()]
        if not roles:
            self.root.bell()
            self.status_var.set("Select a role that has a region (and at least 1 colour) first.")
            return
        t0 = time.perf_counter()
        self.push_undo()
        for r in roles:
            if r.lock == "custom" and r.custom:
                self._last_custom[r.name] = list(r.custom)
            ramp = self.project.image_ramp(r.name)
            if ramp is not None:
                self.project.set_ramp(r.name, ramp)
        who = "Every role" if all_roles else roles[0].label
        self._after_change(f"{who}: using this portrait's own colours (snapped to GBA 15-bit). "
                           f"'Game ramp' goes back to the closest real ramps.", t0)

    def use_game_ramps(self, all_roles: bool = False) -> None:
        """Back to the closest library ramp for the role (or every role)."""
        if not self._can_edit():
            return
        roles = [r for r in (self.project.roles if all_roles else self._roles_for(False)) if r.lock]
        if not roles:
            self.status_var.set("Already using game ramps." if all_roles or self.active else "Select a role first.")
            return
        t0 = time.perf_counter()
        self.push_undo()
        for r in roles:
            if r.lock == "custom" and r.custom:
                self._last_custom[r.name] = list(r.custom)
            self.project.unlock(r.name)
        self.matches.clear()
        who = "Every role" if all_roles else roles[0].label
        self._after_change(f"{who}: back to the closest {SET_SHORT.get(self.project.set_key, '')} ramps.", t0)

    def open_picker(self, role_name: str | None = None) -> None:
        if not self._can_edit() or self.project.original_palette:
            return
        name = role_name or self.active
        r = self.role(name)
        if r is None:
            self.status_var.set("Select a role first: the picked colours go to it.")
            return
        if r.count <= 0:
            self.root.bell()
            self.status_var.set(f"{r.label} has 0 colours: press + first.")
            return
        try:
            if self._picker is not None and self._picker.winfo_exists():
                self._picker.destroy()
        except tk.TclError:
            pass
        self._picker = fe_colours.ColourPicker(self, r.name)

    def apply_custom_colours(self, name: str, colours, snap: bool = True, project=None) -> bool:
        """Called by the picker.  Returns False (and says why) if it cannot apply."""
        if not self._can_edit():
            return False
        r = self.role(name)
        if r is None or r.count <= 0 or (project is not None and project is not self.project):
            self.root.bell()
            self.status_var.set("That role (or image) is gone or has 0 colours now - nothing changed.")
            return False
        t0 = time.perf_counter()
        self.push_undo()
        self.project.set_custom_ramp(name, colours, snap=snap)
        self.active = name
        n = len(colours)
        extra = f" ({n} picked, resampled to {r.count})" if n != r.count else ""
        self._after_change(f"{r.label}: using your colours{extra}. They stay when you change the game set "
                           f"or the colour count.", t0)
        return True

    def edit_swatch(self, name: str, index: int) -> None:
        """Colour chooser for one colour of a role's ramp."""
        if not self._can_edit():
            return
        r = self.role(name)
        ramp = (r.ramp or [])[: max(0, r.count)] if r is not None else []
        if not 0 <= index < len(ramp):
            return
        self.select_role(name)
        res = colorchooser.askcolor(color=hex_of(to_rgb(ramp[index])), parent=self.root,
                                    title=f"{r.label} colour {index + 1} (snapped to GBA 15-bit)")
        if not res or not res[0]:
            return
        t0 = time.perf_counter()
        self.push_undo()
        self.project.set_ramp_color(name, index, tuple(int(round(v)) for v in res[0]))
        self._after_change(f"{r.label}: colour {index + 1} changed (now your own colours).", t0)

    def _swatch_menu(self, e, name: str) -> None:
        r = self.role(name)
        if r is None or self.project is None:
            return
        self.select_role(name)
        i = int((e.x - 1) // 15)
        m = tk.Menu(self.root, tearoff=False, bg=FIELD, fg=FG, activebackground=ACCENT, activeforeground="#ffffff")
        if 0 <= i < min(len(r.ramp or []), r.count):
            m.add_command(label=f"Change colour {i + 1}…", command=lambda: self.edit_swatch(name, i))
        m.add_command(label="Pick colours…", command=lambda: self.open_picker(name))
        m.add_command(label="Image Colors", command=lambda: self.use_image_colours())
        if r.lock:
            m.add_command(label="Back to game ramp", command=lambda: self.use_game_ramps())
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def click_region(self, x: int, y: int, mode: str | None = None) -> None:
        """Flood-select the region at small-image pixel (x, y) for the active role."""
        if not self._can_edit() or self.active is None:
            return
        r = self.role(self.active)
        if r is None:
            return
        if mode is None:
            mode = "replace" if self.adv_var.get() else "add"
        tol = float(self.tol_var.get())
        every = bool(self.every_var.get())
        # look first: a click on background selects nothing and must not touch the role
        probe = self.project.click_region(int(x), int(y), tol, everywhere=every, eyes=(r.name == "eyes"))
        if not probe.any():
            self.root.bell()
            self.status_var.set(f"That is background - click on the {ROLE_NOUN.get(r.name, r.label)} "
                                f"inside the portrait.")
            return
        t0 = time.perf_counter()
        self.push_undo()
        extra = ""
        if r.count == 0 and mode != "remove":
            free = self.project.role_limit - self.project.used_slots()
            if free > 0:               # a role that is clicked should get its own colours
                r.count = min(2, free)
                extra = f" Gave it {r.count} free colour{'s' if r.count != 1 else ''}."
        self.project.region_from_click(int(x), int(y), tol=tol, mode=mode, role=r.name, everywhere=every)
        r = self.role(r.name)
        npx = int(np.count_nonzero(r.mask)) if r.mask is not None else 0
        self.matches.clear()  # the click may also take pixels away from other roles' masks
        best = None
        if r.count > 0 and npx > 0 and not r.lock:
            cands = self.get_matches(r.name)
            if cands:
                best = cands[0]
                self.project.set_ramp(r.name, best)
        self.confirmed.add(r.name)
        verb = {"replace": "set", "add": "extended", "remove": "reduced"}[mode]
        msg = f"{r.label} region {verb}: {npx} px"
        if best is not None:
            msg += f", best ramp {ramp_label(best)}"
        elif r.lock == "image":
            msg += ", its own colours re-read"
        elif r.lock == "custom":
            msg += ", your colours kept"
        msg += "." + extra
        if mode == "replace" and self.adv_var.get():
            nxt = self._next_unconfirmed(r.name)
            if nxt is not None:
                self.active = nxt
                msg += f"  Next: click the {ROLE_NOUN.get(nxt, nxt)}."
            else:
                msg += "  All roles set - fine-tune with Shift/Ctrl+click or pick other ramps."
        self._after_change(msg, t0)

    def recolor_click(self, x: int, y: int, remove: bool = False) -> None:
        """Paint the clicked region with the active role's existing colours
        (no new palette slots), or (remove=True) undo recolouring there."""
        if not self._can_edit():
            return
        r = self.role(self.active)
        if r is None and not remove:
            self.status_var.set("Select a role first: its colours are used for the recolour.")
            return
        if not remove and (r.count <= 0 or not r.ramp):
            self.root.bell()
            self.status_var.set(f"{r.label} has no colours to recolour with - pick a role that has a ramp.")
            return
        tol = float(self.tol_var.get())
        # Recolours stay inside the clicked frame: "same colour in every frame"
        # matches by colour alone, and a near-black tie would grab dark hair in
        # the other frames.  Alt+click the part again in the mini portrait.
        every = False
        probe = self.project.click_region(int(x), int(y), tol, everywhere=every, material=True)
        if not probe.any():
            self.root.bell()
            self.status_var.set("That is background - click on the part you want to recolour.")
            return
        t0 = time.perf_counter()
        self.push_undo()
        region = self.project.recolor_region(int(x), int(y), tol=tol, role=(r.name if r else None),
                                             mode="remove" if remove else "add", everywhere=every)
        self.matches.clear()
        n = int(np.count_nonzero(region))
        if remove:
            msg = f"Recolour removed from {n} px (they use the nearest palette colour again)."
        else:
            msg = (f"Recoloured {n} px with the {r.label} colours (no extra palette slots). "
                   f"Alt+click the same part in the mini portrait too; Alt+Ctrl+click undoes a part.")
        self._after_change(msg, t0)

    def clear_recolors(self) -> None:
        if not self._can_edit() or not self.project.recolor:
            return
        t0 = time.perf_counter()
        self.push_undo()
        self.project.clear_recolor()
        self._after_change("All recolours cleared.", t0)

    def _next_unconfirmed(self, after: str):
        names = self.role_names()
        if after not in names:
            return None
        i = names.index(after)
        for n in names[i + 1:] + names[:i]:
            if n not in self.confirmed:
                return n
        return None

    def ramp_choices(self, name: str) -> list:
        """Rows of the ramp list: own-colour options first, then library matches."""
        r = self.role(name)
        if r is None or r.count <= 0:
            return []
        own = []
        cust = r.custom if r.lock == "custom" else self._last_custom.get(name)
        if cust:
            cols = r.ramp if r.lock == "custom" else fe_portrait.ramp_from_colors(cust, r.count, snap=False)
            own.append({"id": "custom", "lock": "custom", "source": "custom", "label": "Your colours",
                        "colors": [fe_portrait._hex(c) for c in (cols or [])[: r.count]],
                        "custom_colors": [fe_portrait._hex(c) for c in cust]})
        try:
            img = self.project.image_ramp(name)
        except Exception:
            log_error("image_ramp failed:\n" + traceback.format_exc())
            img = None
        if img is not None:
            own.append(img)
        return own + self.get_matches(name)

    def get_matches(self, name: str) -> list:
        if name not in self.matches:
            r = self.role(name)
            if r is None or r.count <= 0:
                self.matches[name] = []
            else:
                t = time.perf_counter()
                try:
                    self.matches[name] = list(self.project.match_ramps(name, k=8) or [])
                except Exception:
                    log_error("match_ramps failed:\n" + traceback.format_exc())
                    self.matches[name] = []
                self.timings["match"] = time.perf_counter() - t
        return self.matches[name]

    # ------------------------------------------------------------ ZoomView callbacks
    def _view_to_small(self, view, ix: int, iy: int):
        if view is self.src_view and self.orig_var.get():
            return self.orig_to_small(ix, iy)
        if 0 <= ix < OUT_W and 0 <= iy < OUT_H:
            return ix, iy
        return None

    def on_pick(self, view, ix: int, iy: int, state: int) -> None:
        if self.project and self.project.original_palette:
            self.status_var.set("Switch back to role colours to edit regions.")
            return
        p = self._view_to_small(view, ix, iy)
        if p is None:
            self.status_var.set("That point is outside the 128×112 portrait area.")
            return
        # Alt is 0x20000 on Windows (0x0008 there is Num Lock); Mod1 elsewhere
        alt = bool(state & (0x20000 if sys.platform == "win32" else 0x0008))
        if alt or self.recolor_var.get():
            self.recolor_click(p[0], p[1], remove=bool(state & 0x0004))
            return
        mode = "remove" if state & 0x0004 else ("add" if state & 0x0001 else None)
        self.click_region(p[0], p[1], mode)

    def on_hover(self, view, ix, iy) -> None:
        if ix is None or self.project is None:
            self.hover_var.set("")
            return
        p = self._view_to_small(view, ix, iy)
        if p is None:
            self.hover_var.set(f"({ix},{iy}) outside 128×112")
            return
        x, y = p
        src = self.project.small[y, x]
        txt = f"x{x:3d} y{y:3d}  {hex_of(src)}"
        if self.result is not None:
            txt += f" → {hex_of(self.result[y, x])}"
        if not self.project.original_palette:
            inside = [r.label for r in self.project.roles if r.mask is not None and r.mask[y, x]]
            txt += "  " + (", ".join(inside) if inside else "no role")
        self.hover_var.set(txt)

    def on_view_change(self, view) -> None:
        other = self.res_view if view is self.src_view else self.src_view
        if (self.left_mode.get() != "Live face" and view.arr is not None and other.arr is not None
                and view.arr.shape[:2] == other.arr.shape[:2]):
            other.copy_view(view)

    def fit_views(self) -> None:
        self.src_view.fit(notify=False)
        self.res_view.fit(notify=False)

    def _on_grid(self) -> None:
        for v in (self.src_view, self.res_view):
            v.show_grid = bool(self.grid_var.get())
            v.request_render()

    def _on_show_original(self) -> None:
        self.left_mode.set("Original" if self.orig_var.get() else "Source")
        self._switch_view()

    def _show_masks(self) -> None:
        if self.left_mode.get() == "Live face":
            self.left_mode.set("Source")
        self._switch_view()

    def _switch_view(self) -> None:
        self.orig_var.set(self.left_mode.get() == "Original")
        if self.left_mode.get() == "Live face":
            self.src_view.grid_remove()
            self.live.grid()
        else:
            self.live.grid_remove()
            self.src_view.grid()
        self.refresh_views(fit=True)

    # ------------------------------------------------------------ refresh
    def refresh_all(self, fit: bool = False) -> None:
        self._ensure_active()
        self.refresh_palette_info()
        if not (self.project and self.project.original_palette):
            self.refresh_roles()
            self.refresh_step()
            self.refresh_ramps()
        self.refresh_views(fit=fit)
        self.refresh_info()
        state = ["!disabled"] if self.undo_stack else ["disabled"]
        self.undo_btn.state(state)
        self.redo_btn.state(["!disabled"] if self.redo_stack else ["disabled"])

    def overlay_small(self) -> np.ndarray:
        p = self.project
        if p.original_palette or not self.tint_var.get():
            return ensure_rgba(p.small).copy()
        base_rgb = p.small[..., :3].astype(np.float32)
        out = base_rgb.copy()
        show_all = bool(self.allmask_var.get())
        order = [r for r in p.roles if r.name != self.active] + [r for r in p.roles if r.name == self.active]
        idx = {r.name: i for i, r in enumerate(p.roles)}
        for r in order:
            if r.mask is None:
                continue
            a = 0.55 if r.name == self.active else (0.30 if show_all else 0.0)
            if a <= 0:
                continue
            tint = np.array(role_tint(r.name, idx[r.name]), np.float32)
            m = r.mask
            out[m] = base_rgb[m] * (1 - a) + tint * a
        h, w = p.small.shape[:2]
        stripes = ((np.arange(h)[:, None] + np.arange(w)[None, :]) % 4) < 2
        for name, m in p.recolor.items():
            if name not in idx:
                continue
            tint = np.array(role_tint(name, idx[name]), np.float32)
            mm = m & stripes
            out[mm] = base_rgb[mm] * 0.35 + tint * 0.65
        res = np.empty(p.small.shape[:2] + (4,), np.uint8)
        res[..., :3] = np.clip(out + 0.5, 0, 255).astype(np.uint8)
        res[..., 3] = 255
        return res

    def overlay_original(self) -> np.ndarray:
        src = self.original
        if self.project.original_palette or not self.tint_var.get():
            out = ensure_rgba(src).copy()
            out[..., 3] = 255
            return out
        small_ov = self.overlay_small()
        xs, ys = self._orig_maps
        h, w = src.shape[:2]
        valid = ys < OUT_H
        yy = np.minimum(ys, OUT_H - 1)
        changed = np.any(small_ov[..., :3] != self.project.small[..., :3], axis=2)
        ch_full = changed[yy][:, xs] & valid[:, None]
        out = ensure_rgba(src).copy()
        if ch_full.any():
            # blend the same tint the small image got: delta = overlay - small
            delta = small_ov[..., :3].astype(np.int16) - self.project.small[..., :3].astype(np.int16)
            d_full = delta[yy][:, xs]
            o = out[..., :3].astype(np.int16)
            o[ch_full] = np.clip(o[ch_full] + d_full[ch_full], 0, 255)
            out[..., :3] = o.astype(np.uint8)
        # darken the 16 cut rows so it is clear they are not part of the output
        if not valid.all():
            cut = out[~valid]
            cut[..., :3] = (cut[..., :3] * 0.35).astype(np.uint8)
            out[~valid] = cut
        out[..., 3] = 255
        return out

    def refresh_views(self, fit: bool = False) -> None:
        self.live.set_result(self.result, self.project)
        if self.project is None:
            self.src_view.set_image(None)
            self.res_view.set_image(None)
            return
        show_orig = bool(self.orig_var.get()) and self.original is not None
        self.src_view.title_var.set("Original" if show_orig else "Downscaled 128×112")
        if self.left_mode.get() != "Live face":
            self.src_view.set_image(self.overlay_original() if show_orig else self.overlay_small(), fit=fit)
        sources = {r.lock for r in self.project.roles if r.count}
        labels = {"image": "Image Colors", "custom": "Custom colors", None: SET_LABEL[self.project.set_key]}
        label = labels[next(iter(sources))] if len(sources) == 1 else "Mixed palette"
        if self.project.original_palette:
            label = "Original palette"
        self.res_view.title_var.set(f"Result  ·  {label}  ·  {len(self.project.palette())} colours")
        self.res_view.set_image(self.result, fit=fit)
        if fit:
            self.root.after_idle(self.fit_views)

    def _show_palette_source(self, source) -> None:
        if not source and self.source_palette and self.source_palette.omitted and not self.custom_var.get():
            count = len(self.source_palette.for_output(True))
            self.source_warning.configure(text=f"Source has {count} colours. GBA allows 16. "
                                               "Custom engine supports the full palette.")
            self.source_warning.pack(before=self.palette_actions, fill="x", pady=(0, 5))
        else:
            self.source_warning.pack_forget()
        self.original_btn.configure(text="Back to Role Colors" if source else "Use Original Palette")
        for button in (self.colours_btn, self.guess_btn):
            button.state(["disabled"] if source else ["!disabled"])
        if not source:
            self.palette_panel.pack_forget()
            self.role_panel.pack(fill="both", expand=True)
            return
        if self._picker is not None and self._picker.winfo_exists():
            self._picker.destroy()
            self._picker = None
        self.role_panel.pack_forget()
        self.palette_panel.pack(fill="both", expand=True)
        self.palette_source.configure(text=source.name)
        n = len(source.omitted)
        note = ""
        if self.project.custom_engine:
            fmt = "RGB" if len(source.for_output(True)) > fe_portrait.INDEXED_MAX else "indexed"
            note = f"Full palette · {fmt} PNG"
        elif n:
            removed = hex_of(source.omitted[0]).upper() if n == 1 else f"{n} least-used colours"
            note = f"GBA omits {removed}. Select Custom engine to keep all {len(source.colors) + n} colours."
        self.palette_note.configure(text=note, foreground=ACCENT if self.project.custom_engine else "#efb769")
        self.palette_offset = 0
        self._palette_page(0)

    def _palette_page(self, direction):
        colors = self.project.original_palette.for_output(self.project.custom_engine)
        size = 20
        last = (len(colors) - 1) // size * size
        start = self.palette_offset = min(last, max(0, self.palette_offset + direction * size))
        if last:
            self.palette_nav.pack(before=self.palette_list, pady=(8, 0))
            self.palette_prev.state(["disabled"] if not start else ["!disabled"])
            self.palette_next.state(["disabled"] if start == last else ["!disabled"])
            self.palette_range.configure(text=f"{start + 1}–{min(start + size, len(colors))} of {len(colors)}")
        else:
            self.palette_nav.pack_forget()
        c = self.palette_list
        c.delete("all")
        row = int(26 * self._ui_scale())
        rows = min(size // 2, (len(colors) + 1) // 2)
        c.configure(height=row * rows)
        for i, rgb in enumerate(colors[start:start+size]):
            x, y = (i // rows) * (self.side_w - 24) // 2, (i % rows) * row
            c.create_rectangle(x, y+3, x+row-6, y+row-3, fill=hex_of(rgb), outline=BORDER)
            c.create_text(x+row, y+row//2, anchor="w", fill=FG, font=MONO,
                          text=f"{start+i:2d}  {hex_of(rgb).upper()}")

    def refresh_palette_info(self) -> None:
        p = self.project
        self._show_palette_source(p.original_palette if p else None)
        bg = (161, 199, 150) if p is None else to_rgb(p.background)
        self.bg_sw.configure(bg=hex_of(bg))
        self.bg_var.set(f"Background  {hex_of(bg).upper()}  (index 0, fixed)")
        if p is None:
            ol = to_rgb(fe_library.set_info(self.lib, self.set_key())["outline"]) if self.lib else (88, 64, 96)
            used, pal = 2, [bg, ol]
        else:
            ol = to_rgb(p.outline)
            pal = [to_rgb(c) for c in p.palette()]
            used = len(pal) if p.original_palette else p.used_slots()
        self.ol_sw.configure(bg=hex_of(ol))
        self.ol_var.set(f"Outline  {hex_of(ol).upper()}  ({SET_SHORT[self.set_key()]} outline)")
        custom = self.custom_var.get()
        self.count_var.set(f"{len(pal)} colours" if custom else f"GBA  {min(used, MAX_COLORS)} / {MAX_COLORS}")
        shared = used - len(pal)
        extra = not custom and used > MAX_COLORS
        self.dup_var.set("Fitted to 16" if extra else f"{shared} shared" if shared > 0 else "")
        c = self.pal_canvas
        c.delete("all")
        cw = max(160, c.winfo_width())
        slots = min(max(MAX_COLORS, len(pal)), cw // 2)
        sz = (cw - 2) / slots
        for i in range(slots):
            x = 1 + int(i * sz)
            if i < len(pal):
                rgb = pal[i * len(pal) // slots] if len(pal) > slots else pal[i]
                c.create_rectangle(x, 1, int((i+1)*sz), 21, fill=hex_of(rgb),
                                   outline=BORDER if sz >= 8 else "")
            else:
                c.create_rectangle(x, 1, x + sz - 2, 21, fill=PANEL, outline=BORDER, dash=(2, 2))

    def _build_role_rows(self) -> None:
        for w in self.roles_frame.winfo_children():
            w.destroy()
        self._role_rows = {}
        names = self.role_names()
        for i, r in enumerate(self.project.roles if self.project else []):
            row = ttk.Frame(self.roles_frame, style="Row.TFrame", padding=(2, 1))
            row.pack(side="top", fill="x", pady=1)
            tint = tk.Canvas(row, width=8, height=18, highlightthickness=0,
                             bg=hex_of(role_tint(r.name, i)))
            tint.pack(side="left", padx=(0, 4))
            rb = ttk.Radiobutton(row, text=f"{i + 1}. {r.label}", variable=self.active_var, value=r.name,
                                 width=15, takefocus=False, command=lambda n=r.name: self.select_role(n))
            rb.pack(side="left")
            minus = ttk.Button(row, text="−", style="Small.TButton", width=2, takefocus=False,
                               command=lambda n=r.name: self.change_count(n, -1))
            minus.pack(side="left")
            cnt = ttk.Label(row, text="0", width=2, anchor="center", style="Row.TLabel")
            cnt.pack(side="left")
            plus = ttk.Button(row, text="+", style="Small.TButton", width=2, takefocus=False,
                              command=lambda n=r.name: self.change_count(n, 1))
            plus.pack(side="left")
            sw = tk.Canvas(row, width=6 * 15 + 24, height=18, highlightthickness=0, bg=PANEL)
            sw.pack(side="left", padx=(6, 0))
            px = ttk.Label(row, text="", width=7, anchor="e", style="RowMuted.TLabel")
            px.pack(side="right")
            chk = ttk.Label(row, text="", width=2, style="Row.TLabel")
            chk.pack(side="right")
            for w in (row, tint, sw, px, chk, cnt):
                w.bind("<Button-1>", lambda e, n=r.name: self.select_role(n))
            sw.bind("<Double-Button-1>", lambda e, n=r.name: self.edit_swatch(n, int((e.x - 1) // 15)))
            sw.bind("<Button-3>", lambda e, n=r.name: self._swatch_menu(e, n))
            self._role_rows[r.name] = dict(row=row, rb=rb, minus=minus, plus=plus, cnt=cnt, sw=sw, px=px,
                                           chk=chk)
        self._role_order = names
        # "Add role" menu
        self.add_menu.delete(0, "end")
        for name, label, cnt in EXTRA_ROLES:
            st = "disabled" if (self.project is None or name in names) else "normal"
            self.add_menu.add_command(label=f"{label} ({cnt})", state=st,
                                      command=lambda n=name, l=label, c=cnt: self.add_role(n, l, c))

    def refresh_roles(self) -> None:
        if self.role_names() != self._role_order:
            self._build_role_rows()
        p = self.project
        if p is None:
            self.rm_btn.state(["disabled"])
            self.add_btn.state(["disabled"])
            return
        self.rm_btn.state(["!disabled"] if self.active and len(p.roles) > 1 else ["disabled"])
        self.add_btn.state(["!disabled"])
        used = p.used_slots()
        for r in p.roles:
            w = self._role_rows.get(r.name)
            if w is None:
                continue
            act = r.name == self.active
            w["row"].configure(style="ActiveRow.TFrame" if act else "Row.TFrame")
            w["rb"].configure(style="Active.TRadiobutton" if act else "TRadiobutton")
            w["cnt"].configure(text=str(r.count), style="ActiveRow.TLabel" if act else "Row.TLabel")
            w["px"].configure(text=str(int(np.count_nonzero(r.mask))) if r.mask is not None else "-",
                              style="ActiveRowMuted.TLabel" if act else "RowMuted.TLabel")
            w["chk"].configure(text="✓" if r.name in self.confirmed else "",
                               style="ActiveRow.TLabel" if act else "Row.TLabel")
            w["minus"].state(["!disabled"] if r.count > self.min_count(r.name) else ["disabled"])
            w["plus"].state(["!disabled"] if used < p.role_limit and r.count < fe_portrait.MAX_RAMP
                            else ["disabled"])
            sw = w["sw"]
            sw.configure(bg=HOVER if act else PANEL)
            sw.delete("all")
            ramp = r.ramp or []
            if not ramp:
                sw.create_text(2, 9, anchor="w", text="(nearest)" if r.count == 0 else "-", fill=MUTED,
                               font=("Segoe UI", 8))
            for j, c in enumerate(ramp[:6]):
                x = 1 + j * 15
                sw.create_rectangle(x, 2, x + 13, 16, fill=hex_of(to_rgb(c)), outline=BORDER)
            if r.lock and ramp:
                sw.create_text(1 + min(len(ramp), 6) * 15 + 1, 9, anchor="w", fill=ACCENT,
                               text="img" if r.lock == "image" else "own", font=("Segoe UI", 7, "bold"))
        self.active_var.set(self.active or "")

    def refresh_step(self) -> None:
        r = self.role(self.active)
        if r is None:
            self.step_var.set("Open an image to start." if self.project is None else "Add a role.")
            return
        names = self.role_names()
        k = names.index(r.name) + 1
        noun = ROLE_NOUN.get(r.name, r.label.lower())
        if getattr(self, "recolor_var", None) is not None and self.recolor_var.get():
            text = (f"RECOLOUR MODE: click a part (e.g. a hair-tie) to paint it with the {r.label} colours "
                    f"- no extra slots. Ctrl+click removes a recolour. Pick another role to use its colours.")
        elif self.adv_var.get():
            text = f"{k}/{len(names)}  ·  Click the {noun} to advance. Shift+click to add and stay."
        else:
            text = f"{r.label}  ·  Click to add regions. Ctrl+click to remove."
        if r.count == 0:
            text += f"\n{r.label} has 0 colours: its pixels use the closest palette colour."
        self.step_var.set(text)

    def refresh_ramps(self) -> None:
        c = self.ramp_canvas
        c.delete("all")
        r = self.role(self.active)
        self._ramp_rows = []
        if r is None:
            self.ramps_hdr.set("MATCHING RAMPS")
            return
        self.ramps_hdr.set(f"MATCHING RAMPS - {r.label} ({r.count} colours, "
                           f"{SET_SHORT.get(self.project.set_key, '')})")
        if r.count <= 0:
            c.create_text(10, 14, anchor="w", text="0 colours: no ramp needed.", fill=MUTED)
            c.configure(scrollregion=(0, 0, 1, 1))
            return
        if r.mask is None or not np.any(r.mask):
            c.create_text(10, 14, anchor="w", text="Click the region on the image first.", fill=MUTED)
            c.configure(scrollregion=(0, 0, 1, 1))
            return
        cands = self.ramp_choices(r.name)
        if not cands:
            c.create_text(10, 14, anchor="w", text="No ramps of this size in this game set.", fill=MUTED)
            c.configure(scrollregion=(0, 0, 1, 1))
            return
        cw = max(200, c.winfo_width())
        n_own = sum(1 for x in cands if x.get("source") in ("image", "custom"))
        for i, cand in enumerate(cands):
            y0 = i * RAMP_ROW_H
            sel = cand.get("id") == r.ramp_id
            hov = i == self._ramp_hover
            fill = "#26354a" if sel else (HOVER if hov else CANVAS_BG)
            c.create_rectangle(1, y0 + 1, cw - 2, y0 + RAMP_ROW_H - 1, fill=fill,
                               outline=ACCENT if sel else BORDER)
            ph = None if cand.get("source") in ("image", "custom") else self._thumb(cand.get("portrait"))
            if ph is not None:
                c.create_image(5, y0 + (RAMP_ROW_H - THUMB_H) // 2, anchor="nw", image=ph)
            x = 5 + THUMB_W + 8
            cols = cand.get("colors") or []
            for j, col in enumerate(cols):
                c.create_rectangle(x + j * 20, y0 + 6, x + j * 20 + 18, y0 + 24, fill=hex_of(to_rgb(col)),
                                   outline="#000000")
            lab = ramp_label(cand)
            c.create_text(x + max(1, len(cols)) * 20 + 6, y0 + 15, anchor="w", text=lab, fill=FG,
                          font=("Segoe UI", 9, "bold"))
            meta = ["best match"] if i == n_own else []
            if cand.get("source") == "image":
                meta.append("this portrait's own colours, GBA 15-bit")
            elif cand.get("source") == "custom":
                meta.append("colours you picked" + (" (not in use)" if not sel else ""))
            lrole = cand.get("role")
            if lrole and lrole not in fe_portrait.ROLE_LIBRARY.get(r.name, (lrole,)):
                meta.append(f"{lrole} ramp")
            sc = cand.get("score")
            if isinstance(sc, (int, float)):
                meta.append(f"score {sc:.3f}")
            uses = cand.get("uses")
            if isinstance(uses, int) and uses > 1:
                meta.append(f"{uses} {'swatches' if cand.get('source') == 'blade' else 'portraits'}")
            if cand.get("subset_of"):
                meta.append("part of longer ramp")
            if cand.get("source") == "blade":
                meta.insert(0, "Blade's sheet")
            elif cand.get("in_refs"):
                meta.append("also on Blade's sheet")
            c.create_text(x, y0 + 37, anchor="w", text=" · ".join(meta), fill=MUTED, font=("Segoe UI", 8))
            if sel:
                c.create_text(cw - 8, y0 + 15, anchor="e", text="in use", fill=ACCENT, font=("Segoe UI", 8, "bold"))
            self._ramp_rows.append(cand)
        c.configure(scrollregion=(0, 0, cw, len(cands) * RAMP_ROW_H))

    def _thumb(self, pid, big: bool = False):
        if not pid or self.lib is None:
            return None
        cache = self._big_thumbs if big else self._thumbs
        if pid not in cache:
            try:
                im = fe_library.cell_thumbnail(self.lib, pid, scale=1).convert("RGBA")
                info = fe_library.get_portrait(self.lib, pid) or {}
                if info.get("sheet"):
                    # reference swatch tile (32x22 hair, 86x90 skin): whole tile, aspect kept
                    if big:
                        k = max(1, min(256 // im.width, 224 // im.height))
                        im = im.resize((im.width * k, im.height * k), Image.NEAREST)
                    else:
                        k = min(THUMB_W / im.width, THUMB_H / im.height)
                        sm = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))),
                                       Image.NEAREST if k >= 1 else Image.BOX)
                        im = Image.new("RGBA", (THUMB_W, THUMB_H), (0, 0, 0, 0))
                        im.paste(sm, ((THUMB_W - sm.width) // 2, (THUMB_H - sm.height) // 2))
                elif big:
                    im = im.resize((im.width * 2, im.height * 2), Image.NEAREST)
                else:
                    # main portrait area (top-left 96x84 of the 128x112 cell), shrunk smoothly
                    im = im.crop((0, 0, min(96, im.width), min(84, im.height))).resize(
                        (THUMB_W, THUMB_H), Image.BOX)
                cache[pid] = ImageTk.PhotoImage(im)
            except Exception:
                log_error("cell_thumbnail failed:\n" + traceback.format_exc())
                cache[pid] = None
        return cache[pid]

    def _ramp_index_at(self, e) -> int:
        y = self.ramp_canvas.canvasy(e.y)
        i = int(y // RAMP_ROW_H)
        return i if 0 <= i < len(getattr(self, "_ramp_rows", [])) else -1

    def _ramp_click(self, e) -> None:
        i = self._ramp_index_at(e)
        if i >= 0:
            self._hide_tip()
            self.apply_ramp(self._ramp_rows[i])

    def _ramp_motion(self, e) -> None:
        i = self._ramp_index_at(e)
        if i != self._ramp_hover:
            self._ramp_hover = i
            self.refresh_ramps()
        if i >= 0 and e.x <= 5 + THUMB_W + 4:
            self._show_tip(self._ramp_rows[i], e)
        else:
            self._hide_tip()

    def _ramp_leave(self) -> None:
        self._hide_tip()
        if self._ramp_hover != -1:
            self._ramp_hover = -1
            self.refresh_ramps()

    def _show_tip(self, cand: dict, e) -> None:
        ph = self._thumb(cand.get("portrait"), big=True)
        if ph is None:
            return
        if self._tip is None:
            t = tk.Toplevel(self.root)
            t.overrideredirect(True)
            t.configure(bg=BORDER)
            lbl = tk.Label(t, bd=0, bg=CANVAS_BG)
            lbl.pack(padx=1, pady=1)
            cap = tk.Label(t, bd=0, bg=PANEL, fg=FG, font=("Segoe UI", 9))
            cap.pack(fill="x", padx=1, pady=(0, 1))
            self._tip = (t, lbl, cap)
        t, lbl, cap = self._tip
        lbl.configure(image=ph)
        lbl.image = ph
        cap.configure(text=ramp_label(cand))
        x = e.x_root - ph.width() - 24
        y = max(0, e.y_root - ph.height() // 2)
        t.geometry(f"+{max(0, x)}+{y}")
        t.deiconify()
        t.lift()

    def _hide_tip(self) -> None:
        if self._tip is not None:
            self._tip[0].withdraw()

    def refresh_info(self) -> None:
        text = ""
        if self.original is not None:
            h, w = self.original.shape[:2]
            text = f"{w}×{h} → {OUT_W}×{OUT_H}"
        self.info_var.set(text)

    # ------------------------------------------------------------ saving
    def _default_dir(self) -> str:
        d = self.settings.get("save_dir") or ""
        if not os.path.isdir(d) and self.image_path:
            d = os.path.dirname(self.image_path)
        return d if os.path.isdir(d) else os.path.expanduser("~")

    def save_png_dialog(self) -> None:
        if not self._can_edit():
            return
        stem = os.path.splitext(os.path.basename(self.image_path or "portrait"))[0]
        suffix = "_custom" if self.project.custom_engine else "_fe"
        path = filedialog.asksaveasfilename(parent=self.root, title=f"Save {self._output_label()} PNG",
                                            defaultextension=".png", filetypes=[("PNG", "*.png")],
                                            initialdir=self._default_dir(), initialfile=f"{stem}{suffix}.png")
        if path:
            self.export_to(path)

    def export_to(self, path: str) -> str | None:
        if self.project is None:
            return None
        try:
            self.project.export_png(path)
        except Exception as e:
            log_error("export_indexed failed:\n" + traceback.format_exc())
            messagebox.showerror(APP_TITLE, f"Could not save:\n{path}\n\n{e}", parent=self.root)
            return None
        self.settings["save_dir"] = os.path.dirname(os.path.abspath(path))
        self.status_var.set(f"Saved {os.path.basename(path)} (128×112, {self._output_label()}).")
        return path

    def _output_label(self):
        n = len(self.project.palette())
        if not self.project.custom_engine:
            return "GBA 16-colour indexed"
        return f"custom {n}-colour indexed" if n <= fe_portrait.INDEXED_MAX else "custom RGB"

    def save_palette_dialog(self) -> None:
        if not self._can_edit():
            return
        stem = os.path.splitext(os.path.basename(self.image_path or "portrait"))[0]
        path = filedialog.asksaveasfilename(parent=self.root, title="Save palette", defaultextension=".hex",
                                            filetypes=[("Hex palette", "*.hex"), ("GIMP palette", "*.gpl")],
                                            initialdir=self._default_dir(), initialfile=f"{stem}_fe.hex")
        if path:
            fe_image.save_palette(path, [to_rgb(c) for c in self.project.palette()])
            self.settings["save_dir"] = os.path.dirname(os.path.abspath(path))
            self.status_var.set(f"Saved palette {os.path.basename(path)}.")

    # ------------------------------------------------------------ misc
    def show_help(self) -> None:
        show_guide(self.root, "Sprite Cleaner")

    def collect_settings(self) -> dict:
        s = self.settings
        s["custom_engine"] = self.custom_var.get()
        s["set_key"] = self.set_key()
        s["tolerance"] = round(float(self.tol_var.get()), 3)
        s["guided_role_selection"] = bool(self.adv_var.get())
        s["show_all_masks"] = bool(self.allmask_var.get())
        s["tint"] = bool(self.tint_var.get())
        s["show_original"] = bool(self.orig_var.get())
        s["grid"] = bool(self.grid_var.get())
        s["everywhere"] = bool(self.every_var.get())
        s["blade_refs"] = bool(self.refs_var.get())
        if self.root.state() == "normal":
            s["geometry"] = self.root.geometry()
        return s

    def on_close(self) -> None:
        for check in self.close_checks:
            try:
                if not check():
                    return
            except Exception:
                log_error("close check failed:\n" + traceback.format_exc())
        try:
            for hook in self.close_hooks:
                try:
                    hook()
                except Exception:
                    log_error("close hook failed:\n" + traceback.format_exc())
            save_fe_settings(self.collect_settings())
        finally:
            self.root.destroy()


def main() -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root, _dnd = fe_dnd.make_root()
    path = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1].strip() else None
    build_main_window(root, path)
    root.mainloop()


def build_main_window(root: tk.Tk, path: str | None = None):
    """Three tabs: Portrait Maker (Nano Banana 3, optional, needs a paid Gemini key) and the
    Sprite Cleaner, plus a Preview tab that animates the
    cleaned sheet (blinks, talking, smiles) at 1x / 3x / 8x.
    Returns (fe_app, portrait_maker, notebook); the preview tab is fe.preview_tab."""
    apply_dark_theme(root)
    s = ttk.Style(root)
    s.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(6, 4, 6, 0))
    s.configure("TNotebook.Tab", background=FIELD, foreground=MUTED, padding=(16, 5), borderwidth=0,
                font=("Segoe UI", 10, "bold"))
    s.map("TNotebook.Tab", background=[("selected", PANEL), ("active", HOVER)],
          foreground=[("selected", "#ffffff"), ("active", FG)])
    nb = ttk.Notebook(root, takefocus=False)
    nb.pack(side="top", fill="both", expand=True)
    pv_frame = ttk.Frame(nb, style="Bar.TFrame")
    pm_frame = ttk.Frame(nb, style="Bar.TFrame")
    sc_frame = ttk.Frame(nb, style="Bar.TFrame")
    nb.add(pm_frame, text="Portrait Maker")      # 1. make the 1024x1024 sprite
    nb.add(sc_frame, text="Sprite Cleaner")      # 2. port it to 128x112
    nb.add(pv_frame, text="Preview")             # 3. test it animated
    fe = FEApp(root, None, parent=sc_frame)
    fe.keys_active = lambda: nb.select() == str(sc_frame)
    pv = None
    try:
        def cleaner_result():
            p = fe.project
            if p is None or fe.result is None:
                return None, None, None
            return fe.result, tuple(p.background), p

        def edit_frames(changes: dict, undo: bool = True, target=None) -> bool:
            """Frame-cleanup edits from the Preview tab go into the cleaner's project
            (only into `target` when given, so a late edit never lands on a newer image)."""
            if fe.project is None or not fe._can_edit():
                return False
            if target is not None and target is not fe.project:
                return False
            if undo:
                fe.push_undo()
            fe.project.frame_fix.update(changes)
            fe._after_change()
            return True

        pv = fe_preview.PreviewTab(pv_frame, root, get_source=cleaner_result, settings=fe.settings,
                                   edit_frames=edit_frames, undo=fe.undo, redo=fe.redo,
                                   theme={"BG": BG, "PANEL": PANEL, "CANVAS_BG": CANVAS_BG, "MUTED": MUTED})
        pv.pack(fill="both", expand=True)
        pv.is_visible = lambda: nb.select() == str(pv_frame)
    except Exception:
        log_error("Preview tab failed to load:\n" + traceback.format_exc())
        ttk.Label(pv_frame, text="The Preview tab failed to load - see error.log.",
                  style="Bar.TLabel").pack(padx=20, pady=20)
    pm = None
    try:
        import nb3_tab
        import nb3_client

        def send_to_cleaner(p: str) -> None:
            nb.select(sc_frame)
            fe.open_path(p)

        pm = nb3_tab.PortraitMakerTab(pm_frame, root, send_to_cleaner=send_to_cleaner,
                                     custom_engine=fe.custom_var, on_engine_change=fe.on_engine_change)
        pm.pack(fill="both", expand=True)
        pm.keys_active = lambda: nb.select() == str(pm_frame)
        fe.reference_path = lambda: pm.reference.path
        fe.close_hooks.append(pm.save_settings)
        fe.close_checks.append(pm.confirm_close)
        has_key = bool(nb3_client.load_api_key()[0])
    except Exception:
        log_error("Portrait Maker tab failed to load:\n" + traceback.format_exc())
        ttk.Label(pm_frame, text="The Portrait Maker tab failed to load - see error.log.",
                  style="Bar.TLabel").pack(padx=20, pady=20)
        has_key = False

    def remember_tab(_e=None):
        sel_s = nb.select()
        on_pm = sel_s == str(pm_frame)
        on_pv = sel_s == str(pv_frame)
        fe.settings["tab"] = "preview" if on_pv else "portrait" if on_pm else "cleaner"
        if on_pv and pv is not None:
            pv.refresh_now()
        if sel_s != str(sc_frame):
            fe._space_release(None)
        # Tk siblings can be named ".!frame" and ".!frame2". Match a whole
        # path component so a hidden editor never retains keyboard focus.
        try:
            w = root.focus_get()
            if w is not None and (w.winfo_toplevel() is not root or str(w).startswith(sel_s + ".")):
                return
            if on_pm and pm is not None:
                pm.focus_prompt()
            elif on_pv and pv is not None:
                pv.view.focus_set()
            else:
                fe.res_view.canvas.focus_set()
        except (KeyError, tk.TclError):
            pass

    nb.bind("<<NotebookTabChanged>>", remember_tab)
    root.bind("<F1>", lambda _: show_guide(root, nb.tab("current", "text")), add="+")
    if pv is not None:
        def preview_shortcut(event):
            if not pv.is_visible() or not event.widget.winfo_viewable():
                return
            if event.widget.winfo_class() in TEXT_CLASSES:
                return
            key = event.keysym.lower()
            if key == "o":
                pv.open_dialog()
            elif key in ("z", "y"):
                redo = key == "y" or bool(event.state & 1)
                pv._history(pv.history_actions[int(redo)])
            elif not _ctrl_or_alt(event) and event.widget is pv.view:
                if key == "space":
                    pv.toggle_play()
                else:
                    pv.step(-1 if key == "left" else 1)
            else:
                return
            return "break"

        for key in ("<space>", "<Left>", "<Right>", "<Control-z>", "<Control-Z>",
                    "<Control-y>", "<Control-Y>", "<Control-o>", "<Control-O>"):
            root.bind(key, preview_shortcut, add="+")
    want = fe.settings.get("tab") or ("portrait" if has_key else "cleaner")
    if path:
        want = "cleaner"
    if want == "preview" and pv is not None:
        nb.select(pv_frame)
    else:
        nb.select(pm_frame if want == "portrait" and pm is not None else sc_frame)
    remember_tab()
    fe.preview_tab = pv
    if path:
        root.after(50, lambda: fe.open_path(path))
    return fe, pm, nb


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log_error(traceback.format_exc())
        raise
