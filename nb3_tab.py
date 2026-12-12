"""Portrait Maker tab: edit a GBA FE portrait sheet with Nano Banana 3 (Gemini API).

Optional - needs a paid Gemini API key.  Layout:
    [ GBA portrait ] [ reference ] [ prompt fields + template ]
    [ result       ] [ history   ] [                         ]
Results always come back as PNG and are auto-saved to nb3_outputs/ (every call
is paid, so nothing is ever lost); 'Send to Sprite Cleaner' hands the PNG to
the Sprite Cleaner in the other tab.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import numpy as np
from PIL import Image, ImageTk

from fe_ui import ACCENT, BG, BORDER, CANVAS_BG, FG, FIELD, HOVER, MUTED, PANEL, Worker, ZoomView, bind_wheel, log_error
from fe_paths import CONFIG_DIR, DATA_DIR
import fe_dnd
from fe_help import show_guide
from fe_editing import bind_editor
import nb3_client

SETTINGS_PATH = os.path.join(CONFIG_DIR, "nb3_settings.json")
OUT_DIR = os.path.join(DATA_DIR, "nb3_outputs")
TITLE = "Portrait Maker"
IMG_TYPES = [("Images", "*.png *.jpg *.jpeg *.webp *.gif *.bmp"), ("All files", "*.*")]
PORTRAIT_LABEL = "GBA Portrait"
REFERENCE_LABEL = "Fullbody Reference"
AI_STUDIO_KEYS = "https://aistudio.google.com/apikey"
HISTORY_MAX = 60
HIST_ROW = 76
TOKEN_RE = re.compile(r"\{(portrait|reference|changes|palette)\}")
UPLOAD_SIZES = {"Original size": None, "128 px wide": 128, "1024 px wide": 1024}
SHEET_GUIDANCE = (
    "Edit the supplied Fire Emblem GBA portrait sheet. Preserve the pixel art style, sheet "
    "layout, and all details I haven't asked to change. Apply the design consistently to "
    "the main portrait, miniature, blink frames, and mouth frames. Keep the frames aligned "
    "and copy the surrounding face pixels exactly. Only the eyes and lips should animate. "
    "Use a maximum of 16 colors.")

DEFAULT_TEMPLATE = (
    "Edit the image of the {portrait} (GBA Portrait) to resemble the {reference} (Fullbody Reference) "
    "in the other image as closely as possible. Transfer all of Fullbody Reference's details, including "
    "eyes, hair, accessories, and clothing. Preserve the GBA Portrait's art style, head angle, "
    "facing direction, and gaze. Keep any hidden eye hidden in every blink frame.\n"
    "\n"
    "{changes}\n"
    "\n"
    "Also edit the mouth frames along the bottom to match the transferred character, as well as the "
    "mini-portrait at the top right and the half and fully-closed eye frames under the mini-portrait. "
    "Keep the frame positions fixed. In each frame, copy the surrounding face pixels exactly, "
    "changing only the eyelids or lips.\n"
    "\n"
    "{palette}")

GBA_PALETTE_LINE = "Keep the color count for the final image at 16 colors."
CUSTOM_PALETTE_LINE = ("Preserve the portrait's original palette, including subtle highlights and shadows. "
                       "Do not reduce the number of colors.")

DEFAULTS = {
    "prompt_mode": "reference",
    "custom_prompt": "",
    "sheet_guidance": True,
    "upload_size": "Original size",
    "portrait_desc": "",
    "reference_desc": "",
    "changes": "",
    "template": DEFAULT_TEMPLATE,
    "aspect": "1:1",
    "size": "1K",
    "thinking": "default",
    "overlay": True,
    "pad_short": True,
    "last_dir": "",
    "save_dir": "",
    "portrait_path": "",
    "reference_path": "",
}
ASPECT_MATCH = "Match portrait"
THINKING_CHOICES = ["default", "minimal", "medium", "high"]

# GBA FE insert layout on the 128-wide grid (matches fe_portrait.py), for the overlay
_FRAME_BOXES = ([(0, 0, 96, 80), (96, 16, 128, 48), (96, 48, 128, 64), (96, 64, 128, 80)]
                + [(32 * c, 80 + 16 * r, 32 * c + 32, 96 + 16 * r) for r in range(2) for c in range(3)])

def open_external(target: str) -> None:
    if sys.platform == "linux":
        # System desktop programs must use the system libraries, not PyInstaller's.
        env = os.environ.copy()
        if getattr(sys, "frozen", False):
            env.pop("LD_LIBRARY_PATH", None)
            if "LD_LIBRARY_PATH_ORIG" in env:
                env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
        subprocess.Popen(["xdg-open", target], env=env)
    elif sys.platform == "win32" and os.path.isdir(target):
        os.startfile(target)
    else:
        webbrowser.open(target)


def compose_prompt(template: str, portrait: str, reference: str, changes: str, custom_engine=False) -> str:
    """Expand template tokens once, leaving braces in user-provided text alone."""
    fields = {"portrait": portrait.strip() or "character", "reference": reference.strip() or "character",
              "changes": changes.strip(), "palette": CUSTOM_PALETTE_LINE if custom_engine else GBA_PALETTE_LINE}
    out = TOKEN_RE.sub(lambda match: fields[match[1]], template)
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def load_settings() -> dict:
    s = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k, dv in DEFAULTS.items():
                v = data.get(k)
                if v is not None and type(v) is type(dv):
                    s[k] = v
    except Exception:
        pass
    if s["aspect"] != ASPECT_MATCH and s["aspect"] not in nb3_client.ASPECT_RATIOS:
        s["aspect"] = "1:1"
    if s["size"] not in nb3_client.IMAGE_SIZES:
        s["size"] = "1K"
    if s["thinking"] not in THINKING_CHOICES:
        s["thinking"] = "default"
    if s["prompt_mode"] not in ("reference", "description"):
        s["prompt_mode"] = "reference"
    if s["upload_size"] not in UPLOAD_SIZES:
        s["upload_size"] = "Original size"
    return s


def save_settings(s: dict) -> None:
    try:
        os.makedirs(os.path.dirname(SETTINGS_PATH), mode=0o700, exist_ok=True)
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
    except Exception:
        log_error("Could not save Portrait Maker settings:\n" + traceback.format_exc())


def is_short_portrait(size) -> bool:
    """A finished GBA portrait insert: 128x112 or any 8:7 multiple (256x224, ...)."""
    w, h = size
    return w > 0 and w * 7 == h * 8


def pad_short_portrait(img: Image.Image) -> Image.Image:
    """8:7 portrait -> square, adding the missing bottom rows (16 at 128x112) in the
    background colour (the top-left pixel, index 0 in GBA portraits).  Other sizes
    are returned unchanged."""
    if not is_short_portrait(img.size):
        return img
    img = img.convert("RGBA")
    out = Image.new("RGBA", (img.width, img.width), img.getpixel((0, 0)))
    out.paste(img, (0, 0))
    return out


def prepare_portrait(img: Image.Image, pad: bool, upload_size: str) -> tuple[Image.Image, bool]:
    """Pad at source resolution, then resize without mixing pixel colors."""
    padded = pad and is_short_portrait(img.size)
    if padded:
        img = pad_short_portrait(img)
    width = UPLOAD_SIZES[upload_size]
    if width and width != img.width:
        height = max(1, round(img.height * width / img.width))
        img = img.resize((width, height), Image.Resampling.NEAREST)
    return img, padded


def png_bytes(img: Image.Image) -> bytes:
    b = io.BytesIO()
    img.save(b, format="PNG")
    return b.getvalue()


def load_rgba(path: str) -> Image.Image:
    with Image.open(path) as im:
        im.load()
        return im.convert("RGBA")


# --------------------------------------------------------------------------
# image panel
# --------------------------------------------------------------------------
class ImagePanel(ttk.Frame):
    """Fit-to-panel image preview with drop support, optional FE frame overlay."""

    def __init__(self, master, title: str, placeholder: str, on_open=None, on_drop=None, on_clear=None):
        super().__init__(master)
        self.image: Image.Image | None = None
        self.path = ""
        self.placeholder = placeholder
        self.overlay = False
        self.alt_image: Image.Image | None = None   # shown instead while 'Compare' is held
        self._photo = None
        self._geom = None
        hdr = ttk.Frame(self)
        hdr.pack(side="top", fill="x")
        self.title_var = tk.StringVar(value=title)
        ttk.Label(hdr, textvariable=self.title_var, style="Header.TLabel").pack(side="left", padx=(2, 0))
        self.buttons = ttk.Frame(hdr)
        self.buttons.pack(side="right")
        if on_clear:
            ttk.Button(self.buttons, text="✕", width=3, command=on_clear, takefocus=False).pack(side="right")
        if on_open:
            ttk.Button(self.buttons, text="Open…", command=on_open, takefocus=False).pack(side="right", padx=(0, 3))
        self.canvas = tk.Canvas(self, bg=CANVAS_BG, highlightthickness=1, highlightbackground=BORDER,
                                highlightcolor=BORDER)
        self.canvas.pack(side="top", fill="both", expand=True, pady=(2, 0))
        self.info_var = tk.StringVar()
        ttk.Label(self, textvariable=self.info_var, style="Muted.TLabel").pack(side="top", anchor="w")
        self.canvas.bind("<Configure>", lambda e: self.render())
        self.canvas.bind("<Double-Button-1>", lambda e: self.open_viewer())
        if on_open:
            self.canvas.bind("<Button-1>", lambda e: on_open() if self.image is None else None)
        if on_drop:
            fe_dnd.enable_drop([self.canvas, hdr], on_drop, self.set_highlight)

    def set_highlight(self, on: bool) -> None:
        self.canvas.configure(highlightthickness=3 if on else 1,
                              highlightbackground=ACCENT if on else BORDER)

    def set_image(self, img: Image.Image | None, path: str = "", info: str = "") -> None:
        self.image, self.path = img, path
        if img is not None and not info:
            info = f"{img.width}×{img.height}" + (f"   {os.path.basename(path)}" if path else "")
        self.info_var.set(info if img is not None else "")
        self.render()

    def render(self) -> None:
        c = self.canvas
        c.delete("all")
        cw, ch = c.winfo_width(), c.winfo_height()
        img = self.alt_image if self.alt_image is not None else self.image
        if img is None:
            self._photo = None
            c.create_text(cw // 2, ch // 2, text=self.placeholder, fill=MUTED, font=("Segoe UI", 10),
                          justify="center", width=max(60, cw - 20))
            return
        if cw < 8 or ch < 8:
            return
        w, h = img.size
        z = min((cw - 8) / w, (ch - 8) / h)
        if z >= 1:
            z = float(int(z))
            disp = img.resize((max(1, int(w * z)), max(1, int(h * z))), Image.NEAREST)
        else:
            disp = img.resize((max(1, int(w * z)), max(1, int(h * z))), Image.BOX)
        x0, y0 = (cw - disp.width) // 2, (ch - disp.height) // 2
        bg = Image.new("RGBA", disp.size, (44, 46, 51, 255))
        self._photo = ImageTk.PhotoImage(Image.alpha_composite(bg, disp).convert("RGB"))
        c.create_image(x0, y0, anchor="nw", image=self._photo)
        self._geom = (x0, y0, disp.width, disp.height)
        if self.overlay:
            self._draw_overlay(x0, y0, disp.width, disp.height)

    def _draw_overlay(self, x0, y0, dw, dh) -> None:
        s = dw / 128.0                       # fixed 128-wide grid, like the Sprite Cleaner
        c = self.canvas
        for (a, b, cc, d) in _FRAME_BOXES:
            c.create_rectangle(x0 + a * s, y0 + b * s, x0 + cc * s, y0 + d * s, outline="#ffd400", dash=(4, 3))
        ycut = y0 + 112 * s
        if ycut < y0 + dh - 1:                 # the bottom 16 rows the Sprite Cleaner cuts
            c.create_rectangle(x0, ycut, x0 + dw, y0 + dh, outline="", fill="#ff3b3b", stipple="gray25")

    def open_viewer(self) -> None:
        img = self.alt_image if self.alt_image is not None else self.image
        if img is None:
            return
        top = tk.Toplevel(self)
        top.title(self.title_var.get() + (f" - {os.path.basename(self.path)}" if self.path else ""))
        top.configure(bg=BG)
        sw, sh = top.winfo_screenwidth(), top.winfo_screenheight()
        top.geometry(f"{min(1100, sw - 80)}x{min(900, sh - 120)}")

        class _Adapter:
            space_down = False

            def on_hover(self, *a):
                pass

            def on_view_change(self, *a):
                pass

            def on_pick(self, *a):
                pass

        zv = ZoomView(top, _Adapter(), "Wheel: zoom   Right/middle-drag: pan   F: fit   Esc: close")
        zv.pack(fill="both", expand=True, padx=6, pady=6)
        zv.set_image(np.asarray(img.convert("RGBA")), fit=True)
        top.bind("<Escape>", lambda e: top.destroy())
        top.bind("<KeyPress-f>", lambda e: zv.fit())
        top.focus_set()


# --------------------------------------------------------------------------
# the tab
# --------------------------------------------------------------------------
class PortraitMakerTab(ttk.Frame):
    def __init__(self, master, root: tk.Tk, send_to_cleaner=None, custom_engine=None, on_engine_change=None):
        super().__init__(master, style="Bar.TFrame")
        self.root = root
        self.send_to_cleaner = send_to_cleaner
        self.custom_var = custom_engine if custom_engine is not None else tk.BooleanVar(value=False)
        self.on_engine_change = on_engine_change
        self.portrait_color_count = 0
        self.keys_active = lambda: True
        self.s = load_settings()
        self.worker = Worker(root, self._task_error)
        self.busy = False
        self.gen = 0
        self.t_start = 0.0
        self.result_path = ""
        self._thumbs: dict = {}
        self._hist: list[str] = []
        self._hist_sel = ""
        self._meta: dict = {}
        self._build_styles()
        self._build()
        self.custom_var.trace_add("write", lambda *_: self._update_portrait_warning())
        self._load_initial_images()
        self.refresh_key_status()
        self.refresh_history()
        root.bind("<Control-Return>", self._ctrl_enter, add="+")

    # ------------------------------------------------------------ UI
    def _build_styles(self) -> None:
        s = ttk.Style(self.root)
        s.configure("Muted.TLabel", background=PANEL, foreground=MUTED)
        s.configure("Warn.TLabel", background=PANEL, foreground="#ffd479")
        s.configure("Key.TLabel", background=PANEL, foreground=FG)
        s.configure("Engine.TCheckbutton", font=("Segoe UI", 10, "bold"), padding=(8, 4),
                    background=FIELD, foreground="#ffffff")
        s.map("Engine.TCheckbutton", background=[("selected", "#2f6fbf"), ("active", HOVER)],
              indicatorbackground=[("selected", "#ffffff"), ("!selected", PANEL)])

    def _build(self) -> None:
        # ---- toolbar ----
        tb = ttk.Frame(self, padding=(6, 5))
        tb.pack(side="top", fill="x")
        ttk.Button(tb, text="Help", command=self.show_help).pack(side="right")
        ttk.Button(tb, text="API key…", command=self.key_dialog, takefocus=False).pack(side="left")
        self.key_var = tk.StringVar()
        self.key_lbl = ttk.Label(tb, textvariable=self.key_var, style="Key.TLabel")
        self.key_lbl.pack(side="left", padx=(6, 0))
        ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Label(tb, text="Output").pack(side="left")
        self.size_var = tk.StringVar(value=self.s["size"])
        ttk.Combobox(tb, textvariable=self.size_var, values=nb3_client.IMAGE_SIZES, state="readonly",
                     width=4, takefocus=False).pack(side="left", padx=(4, 10))
        ttk.Label(tb, text="Aspect").pack(side="left")
        self.aspect_var = tk.StringVar(value=self.s["aspect"])
        ttk.Combobox(tb, textvariable=self.aspect_var, values=[ASPECT_MATCH] + nb3_client.ASPECT_RATIOS,
                     state="readonly", width=14, takefocus=False).pack(side="left", padx=(4, 10))
        ttk.Label(tb, text="Thinking").pack(side="left")
        self.think_var = tk.StringVar(value=self.s["thinking"])
        ttk.Combobox(tb, textvariable=self.think_var, values=THINKING_CHOICES, state="readonly", width=8,
                     takefocus=False).pack(side="left", padx=(4, 10))
        ttk.Separator(tb, orient="vertical").pack(side="left", fill="y", padx=4)
        self.gen_btn = ttk.Button(tb, text="Generate  (Ctrl+Enter)", style="Accent.TButton",
                                  command=self.generate, takefocus=False)
        self.gen_btn.pack(side="left", padx=(6, 0))
        self.progress = ttk.Progressbar(tb, mode="indeterminate", length=110)
        self.elapsed_var = tk.StringVar()
        self.elapsed_lbl = ttk.Label(tb, textvariable=self.elapsed_var)
        ttk.Label(tb, text="Paid per generation", style="Muted.TLabel").pack(side="right", padx=8)

        # ---- status bar ----
        sb = ttk.Frame(self, style="Bar.TFrame", padding=(6, 3))
        sb.pack(side="bottom", fill="x")
        self.status_var = tk.StringVar(value="Drop the GBA portrait sheet and a reference image, then Generate.")
        ttk.Label(sb, textvariable=self.status_var, style="Bar.TLabel").pack(side="left")

        # ---- body: 3 columns x 2 rows ----
        body = ttk.Frame(self, style="Bar.TFrame", padding=(6, 2))
        body.pack(side="top", fill="both", expand=True)
        for c, wgt in ((0, 3), (1, 3), (2, 3)):
            body.columnconfigure(c, weight=wgt, uniform="col")
        body.rowconfigure(0, weight=1, uniform="row")
        body.rowconfigure(1, weight=1, uniform="row")

        self.portrait = ImagePanel(body, "GBA PORTRAIT",
                                   "Drop the GBA portrait sheet here\n(or click to open)",
                                   on_open=lambda: self.open_dialog("portrait"),
                                   on_drop=lambda ps: self.on_drop("portrait", ps),
                                   on_clear=lambda: self.set_input("portrait", ""))
        self.portrait.grid(row=0, column=0, sticky="nsew", padx=(0, 4), pady=(0, 4))
        self.portrait_src: Image.Image | None = None      # as loaded (before padding)
        controls = ttk.Frame(self.portrait)
        controls.pack(before=self.portrait.canvas, fill="x", pady=(3, 2))
        options = ttk.Frame(controls)
        options.grid(row=0, column=0, sticky="w")
        ttk.Label(options, text="Upload").pack(side="left")
        self.upload_var = tk.StringVar(value=self.s["upload_size"])
        upload = ttk.Combobox(options, textvariable=self.upload_var, values=list(UPLOAD_SIZES),
                              state="readonly", width=14)
        upload.pack(side="left", padx=(5, 10))
        self.pad_var = tk.BooleanVar(value=bool(self.s["pad_short"]))
        ttk.Checkbutton(options, text="Pad to square", variable=self.pad_var,
                        takefocus=False).pack(side="left")
        self.custom_cb = ttk.Checkbutton(controls, text="Custom Engine", style="Engine.TCheckbutton",
                                         variable=self.custom_var, command=self.on_engine_change)
        self.custom_cb.grid(row=0, column=1, padx=(10, 0), sticky="w")

        def fit_options(event):
            # Reference mode has half the portrait width of Description mode.
            wrap = event.width < options.winfo_reqwidth() + 10 + self.custom_cb.winfo_reqwidth()
            if self.custom_cb.grid_info()["row"] != int(wrap):
                self.custom_cb.grid_configure(row=int(wrap), column=0 if wrap else 1,
                                              padx=0 if wrap else (10, 0), pady=(4, 0) if wrap else 0)

        controls.bind("<Configure>", fit_options)
        for var in (self.upload_var, self.pad_var):
            var.trace_add("write", lambda *_: self._show_portrait())
        self.portrait.palette_warning = ttk.Label(self.portrait, wraplength=310)
        self.portrait.bind("<Configure>", lambda e: self.portrait.palette_warning.configure(
            wraplength=max(160, e.width - 12)), add="+")

        self.reference = ImagePanel(body, "FULL-BODY REFERENCE",
                                    "Drop the reference image here\n(or click to open)",
                                    on_open=lambda: self.open_dialog("reference"),
                                    on_drop=lambda ps: self.on_drop("reference", ps),
                                    on_clear=lambda: self.set_input("reference", ""))
        self.reference.grid(row=0, column=1, sticky="nsew", padx=4, pady=(0, 4))

        # result panel (under the portrait, for easy comparison)
        self.result = ImagePanel(body, "RESULT", "The generated PNG appears here.")
        self.result.grid(row=1, column=0, sticky="nsew", padx=(0, 4), pady=(4, 0))
        rb = self.result.buttons
        self.cmp_btn = ttk.Button(rb, text="Compare", takefocus=False)
        self.cmp_btn.pack(side="left", padx=(0, 3))
        self.cmp_btn.bind("<ButtonPress-1>", lambda e: self._compare(True))
        self.cmp_btn.bind("<ButtonRelease-1>", lambda e: self._compare(False))
        self.overlay_var = tk.BooleanVar(value=bool(self.s["overlay"]))
        ttk.Checkbutton(rb, text="Frame overlay", variable=self.overlay_var, takefocus=False,
                        command=self._on_overlay).pack(side="left", padx=(0, 6))
        actions = ttk.Frame(self.result)
        actions.pack(before=self.result.canvas, side="bottom", fill="x", pady=(3, 0))
        ttk.Button(actions, text="Save PNG…", command=self.save_result_dialog, takefocus=False).pack(side="left")
        self.send_btn = ttk.Button(actions, text="Send to Sprite Cleaner ▶", style="Accent.TButton",
                                   command=self.send_result, takefocus=False)
        self.send_btn.pack(side="right")
        for p in (self.portrait, self.result):
            p.overlay = bool(self.overlay_var.get())

        # history (under the reference)
        hf = ttk.Frame(body)
        hf.grid(row=1, column=1, sticky="nsew", padx=4, pady=(4, 0))
        hh = ttk.Frame(hf)
        hh.pack(side="top", fill="x")
        ttk.Label(hh, text="HISTORY", style="Header.TLabel").pack(side="left", padx=2)
        ttk.Button(hh, text="Open folder", command=self.open_out_dir, takefocus=False).pack(side="right")
        ttk.Button(hh, text="Use as portrait", command=self.use_result_as_portrait,
                   takefocus=False).pack(side="right", padx=(0, 3))
        hl = ttk.Frame(hf)
        hl.pack(side="top", fill="both", expand=True, pady=(2, 0))
        self.hist_canvas = tk.Canvas(hl, bg=CANVAS_BG, highlightthickness=1, highlightbackground=BORDER)
        hsb = ttk.Scrollbar(hl, orient="vertical", command=self.hist_canvas.yview)
        self.hist_canvas.configure(yscrollcommand=hsb.set)
        hsb.pack(side="right", fill="y")
        self.hist_canvas.pack(side="left", fill="both", expand=True)
        hc = self.hist_canvas
        hc.bind("<Configure>", lambda e: self.render_history())
        hc.bind("<Button-1>", self._hist_click)
        hc.bind("<Double-Button-1>", lambda e: self._hist_click(e) and self.result.open_viewer())
        hc.bind("<Button-3>", self._hist_menu)
        bind_wheel(hc, lambda e, step: hc.yview_scroll(-step, "units"))
        self.hist_menu = tk.Menu(hc, tearoff=False, bg=FIELD, fg=FG, activebackground=ACCENT,
                                 activeforeground="#ffffff")
        self.hist_menu.add_command(label="Send to Sprite Cleaner", command=self.send_result)
        self.hist_menu.add_command(label="Use as portrait", command=self.use_result_as_portrait)
        self.hist_menu.add_command(label="Save PNG as…", command=self.save_result_dialog)
        self.hist_menu.add_command(label="Show prompt used", command=self.show_result_prompt)
        self.hist_menu.add_separator()
        self.hist_menu.add_command(label="Delete from history", command=self.delete_result)

        # prompt column (full height)
        pf = ttk.Frame(body, padding=(6, 0, 0, 0))
        pf.grid(row=0, column=2, rowspan=2, sticky="nsew", padx=(4, 0))
        self._build_prompt(pf)

    def _build_prompt(self, parent) -> None:
        ttk.Label(parent, text="PROMPT", style="Header.TLabel").pack(anchor="w")
        tabs = self.prompt_tabs = ttk.Notebook(parent, takefocus=False)
        tabs.pack(fill="both", expand=True)
        pf = ttk.Frame(tabs, padding=(6, 4))
        custom = ttk.Frame(tabs, padding=(6, 4))
        tabs.add(pf, text="Reference")
        tabs.add(custom, text="Description")
        ttk.Label(custom, text="Character description and edits", style="Header.TLabel").pack(anchor="w", pady=(6, 4))
        hint = ttk.Label(custom, text="Only the portrait is sent. Describe a new character or list the changes "
                         "you want to make to this one.", style="Muted.TLabel", wraplength=300, justify="left")
        hint.pack(anchor="w", pady=(0, 8))
        custom.bind("<Configure>", lambda e: hint.configure(wraplength=max(120, e.width - 16)))
        self.custom_txt = self._text(custom, height=10)
        self.custom_txt.insert("1.0", self.s["custom_prompt"])
        self.custom_txt.master.pack(fill="both", expand=True)
        self.guidance_var = tk.BooleanVar(value=self.s["sheet_guidance"])
        ttk.Checkbutton(custom, text="Include GBA layout and animation instructions",
                        variable=self.guidance_var).pack(anchor="w", pady=(8, 4))
        ttk.Button(custom, text="Preview final…", command=self.preview_prompt).pack(anchor="e", pady=4)
        ttk.Label(pf, text="Portrait description  →  {portrait}").pack(side="top", anchor="w", pady=(6, 0))
        self.pdesc_var = tk.StringVar(value=self.s["portrait_desc"])
        self.pdesc_entry = ttk.Entry(pf, textvariable=self.pdesc_var)
        self.pdesc_entry.pack(side="top", fill="x")
        bind_editor(self.pdesc_entry, variable=self.pdesc_var)
        ttk.Label(pf, text="Reference description  →  {reference}").pack(side="top", anchor="w", pady=(6, 0))
        self.rdesc_var = tk.StringVar(value=self.s["reference_desc"])
        self.rdesc_entry = ttk.Entry(pf, textvariable=self.rdesc_var)
        self.rdesc_entry.pack(side="top", fill="x")
        bind_editor(self.rdesc_entry, variable=self.rdesc_var)
        ttk.Label(pf, text="Extra changes (optional)  →  {changes}").pack(side="top", anchor="w", pady=(6, 0))
        self.changes_txt = self._text(pf, height=4)
        self.changes_txt.insert("1.0", self.s["changes"])
        self.changes_txt.master.pack(side="top", fill="x")

        th = ttk.Frame(pf)
        th.pack(side="top", fill="x", pady=(10, 0))
        ttk.Label(th, text="Prompt template (editable)").pack(side="left")
        ttk.Button(th, text="Reset", command=self.reset_template, takefocus=False).pack(side="right")
        ttk.Button(th, text="Preview final…", command=self.preview_prompt,
                   takefocus=False).pack(side="right", padx=(0, 3))
        # bottom-up: hint, then the template text fills the rest
        ttk.Label(pf, text="Gold tokens use the fields above. {palette} follows Custom Engine. "
                           "Preview final shows the exact prompt.", style="Muted.TLabel",
                  wraplength=360, justify="left").pack(side="bottom", anchor="w", pady=(4, 0))
        self.tmpl_txt = self._text(pf, height=10)
        # Migrate only the managed final instruction from earlier versions.
        template = self.s["template"]
        for line in (GBA_PALETTE_LINE, CUSTOM_PALETTE_LINE):
            if template.rstrip().endswith(line):
                template = template[:template.rfind(line)] + "{palette}" + template[len(template.rstrip()):]
                break
        self.tmpl_txt.insert("1.0", template)
        self.tmpl_txt.master.pack(side="top", fill="both", expand=True, pady=(2, 0))
        self.tmpl_txt.tag_configure("token", foreground="#ffd479", font=("Segoe UI", 10, "bold"))
        self.tmpl_txt.bind("<<Modified>>", self._on_tmpl_modified)
        self.tmpl_txt.edit_modified(False)
        self.tmpl_txt.edit_reset()
        self.custom_txt.edit_reset()
        self.changes_txt.edit_reset()
        self._reference_focus = self.pdesc_entry
        for editor in (self.pdesc_entry, self.rdesc_entry, self.changes_txt, self.tmpl_txt):
            editor.bind("<FocusIn>", self._remember_editor, add="+")
        self._highlight_tokens()
        pf.bind("<Configure>", lambda e: [w.configure(wraplength=max(120, e.width - 16))
                                          for w in pf.pack_slaves() if isinstance(w, ttk.Label)
                                          and str(w.cget("wraplength")) not in ("", "0")])
        tabs.select(1 if self.s["prompt_mode"] == "description" else 0)
        tabs.bind("<<NotebookTabChanged>>", self._prompt_changed)
        self._prompt_changed()

    def description_mode(self) -> bool:
        return self.prompt_tabs.index("current") == 1

    def _prompt_changed(self, _event=None) -> None:
        if self.description_mode():
            self.reference.grid_remove()
            self.portrait.grid_configure(columnspan=2)
            self.status_var.set("Description mode sends only the starting portrait and your prompt.")
        else:
            self.portrait.grid_configure(columnspan=1)
            self.reference.grid()
            self.status_var.set("Open a GBA portrait and a full-body reference, then describe the changes.")
        if self.winfo_ismapped() and self.keys_active():
            self.focus_prompt()

    def _remember_editor(self, event):
        self._reference_focus = event.widget

    def focus_prompt(self):
        target = self.custom_txt if self.description_mode() else self._reference_focus
        target.focus_set()

    def _text(self, parent, height: int, gen_key: bool = True) -> tk.Text:
        fr = ttk.Frame(parent)
        t = tk.Text(fr, height=height, wrap="word", undo=True, bg=FIELD, fg=FG, insertbackground=FG,
                    selectbackground=ACCENT, relief="flat", highlightthickness=1, highlightbackground=BORDER,
                    highlightcolor=ACCENT, font=("Segoe UI", 10), padx=6, pady=4)
        sb = ttk.Scrollbar(fr, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        bind_editor(t, readonly=not gen_key)
        if gen_key:
            t.bind("<Control-Return>", self._ctrl_enter)  # before Text inserts a newline
        sb.pack(side="right", fill="y")
        t.pack(side="left", fill="both", expand=True)
        return t

    def _on_tmpl_modified(self, _e=None) -> None:
        if self.tmpl_txt.edit_modified():
            self._highlight_tokens()
            self.tmpl_txt.edit_modified(False)

    def _highlight_tokens(self) -> None:
        t = self.tmpl_txt
        t.tag_remove("token", "1.0", "end")
        text = t.get("1.0", "end-1c")
        for m in TOKEN_RE.finditer(text):
            t.tag_add("token", f"1.0+{m.start()}c", f"1.0+{m.end()}c")

    # ------------------------------------------------------------ prompt
    def template(self) -> str:
        return self.tmpl_txt.get("1.0", "end-1c")

    def changes(self) -> str:
        return self.changes_txt.get("1.0", "end-1c")

    def final_prompt(self) -> str:
        if self.description_mode():
            text = self.custom_txt.get("1.0", "end-1c").strip()
            guidance = SHEET_GUIDANCE
            if self.custom_var.get():
                guidance = guidance.replace("Use a maximum of 16 colors.", CUSTOM_PALETTE_LINE)
            return f"{guidance}\n\n{text}" if text and self.guidance_var.get() else text
        return compose_prompt(self.template(), self.pdesc_var.get(), self.rdesc_var.get(),
                              self.changes(), self.custom_var.get())

    def _update_portrait_warning(self):
        count = self.portrait_color_count
        label = self.portrait.palette_warning
        if count <= 16:
            label.pack_forget()
            return
        amount = f"{count:,}" if count <= 128 * 128 else "Over 16,384"
        msg = f"{amount} colours exceed the GBA limit of 16."
        custom = self.custom_var.get()
        if not custom:
            msg += " Choose Custom Engine to keep the full palette."
        label.configure(text=msg, foreground=MUTED if custom else "#efb769")
        label.pack(before=self.portrait.canvas, fill="x", pady=(2, 0))

    def reset_template(self) -> None:
        default = DEFAULT_TEMPLATE
        if self.template().strip() != default.strip() and not messagebox.askyesno(
                TITLE, "Replace the template with the default one?", parent=self.root):
            return
        self.tmpl_txt.edit_separator()
        self.tmpl_txt.replace("1.0", "end-1c", default)
        self.tmpl_txt.edit_separator()
        self._highlight_tokens()

    def preview_prompt(self) -> None:
        self._prompt_window("Final prompt", self.final_prompt())

    def _prompt_window(self, title, prompt, details=""):
        top = tk.Toplevel(self)
        top.transient(self.root)
        top.title(title)
        top.configure(bg=PANEL)
        top.geometry("640x420")
        if details:
            ttk.Label(top, text=details, wraplength=610, style="Muted.TLabel").pack(
                anchor="w", padx=8, pady=(8, 0))
        t = self._text(top, height=16, gen_key=False)
        t.insert("1.0", prompt)
        t.edit_reset()
        t.configure(state="disabled", takefocus=True)
        bf = ttk.Frame(top, padding=(8, 0, 8, 8))
        bf.pack(side="bottom", fill="x")
        t.master.pack(fill="both", expand=True, padx=8, pady=(8, 4))

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(prompt)
            self.status_var.set("Prompt copied to the clipboard.")

        def close():
            top.destroy()
            if self.keys_active():
                self.focus_prompt()

        ttk.Button(bf, text="Copy prompt", command=copy).pack(side="left")
        ttk.Button(bf, text="Close", command=close).pack(side="right")
        top.bind("<Escape>", lambda e: close())
        top.protocol("WM_DELETE_WINDOW", close)
        t.focus_set()

    # ------------------------------------------------------------ inputs
    def _load_initial_images(self) -> None:
        for which in ("portrait", "reference"):
            p = self.s.get(f"{which}_path") or ""
            if p and os.path.isfile(p):
                self.set_input(which, p, quiet=True)

    def open_dialog(self, which: str) -> None:
        d = self.s.get("last_dir") or os.path.expanduser("~")
        path = filedialog.askopenfilename(parent=self.root, filetypes=IMG_TYPES,
                                          title="Open GBA portrait sheet" if which == "portrait"
                                          else "Open reference image", initialdir=d if os.path.isdir(d) else None)
        if path:
            self.set_input(which, path)

    def on_drop(self, which: str, paths: list[str]) -> None:
        self.set_input(which, paths[0])
        if len(paths) > 1 and not self.description_mode():
            self.set_input("reference" if which == "portrait" else "portrait", paths[1])

    def set_input(self, which: str, path: str, quiet: bool = False) -> None:
        panel = self.portrait if which == "portrait" else self.reference
        if not path:
            panel.set_image(None)
            if which == "portrait":
                self.portrait_src = None
                self.portrait_color_count = 0
                self._update_portrait_warning()
            self.s[f"{which}_path"] = ""
            return
        try:
            img = load_rgba(path)
        except Exception as e:
            if not quiet:
                messagebox.showerror(TITLE, f"Could not open image:\n{path}\n\n{e}", parent=self.root)
            return
        if which == "portrait":
            # Only the unpadded GBA sheet has a palette budget.
            entries = img.getcolors(maxcolors=128 * 128)
            if entries is None:
                self.portrait_color_count = 128 * 128 + 1
            else:
                self.portrait_color_count = len({c[:3] if c[3] >= 128 else None for _, c in entries})
            self._update_portrait_warning()
            self.portrait_src = img
            self.portrait.path = path
            self._show_portrait()
        else:
            panel.set_image(img, path)
        self.s[f"{which}_path"] = os.path.abspath(path)
        self.s["last_dir"] = os.path.dirname(os.path.abspath(path))
        if which == "portrait" and self.result.image is not None:
            self.result.alt_image = None
        if not quiet:
            self.status_var.set(f"{'Portrait' if which == 'portrait' else 'Reference'}: {os.path.basename(path)}")

    def portrait_to_send(self) -> tuple[Image.Image | None, bool]:
        """(image that will be sent, whether it was padded)."""
        img = self.portrait_src
        if img is None:
            return None, False
        return prepare_portrait(img, self.pad_var.get(), self.upload_var.get())

    def _show_portrait(self) -> None:
        """Show the portrait exactly as it will be sent (padded or not)."""
        img, padded = self.portrait_to_send()
        if img is None:
            self.portrait.set_image(None)
            return
        name = os.path.basename(self.portrait.path)
        w, h = self.portrait_src.size
        info = f"Upload {img.width}×{img.height}"
        if img.size != (w, h):
            info += f"  ·  from {w}×{h}"
        if padded:
            info += "  ·  padded"
        self.portrait.set_image(img, self.portrait.path, f"{info}  ·  {name}")

    def _on_overlay(self) -> None:
        for p in (self.portrait, self.result):
            p.overlay = bool(self.overlay_var.get())
            p.render()

    def _compare(self, on: bool) -> None:
        if on and self.portrait.image is not None and self.result.image is not None:
            self.result.alt_image = self.portrait.image
            self.result.title_var.set("RESULT  (showing the original portrait)")
        else:
            self.result.alt_image = None
            self.result.title_var.set("RESULT")
        self.result.render()

    # ------------------------------------------------------------ key
    def refresh_key_status(self) -> None:
        key, src = nb3_client.load_api_key()
        if not key:
            self.key_var.set("Gemini key required")
            self.key_lbl.configure(style="Warn.TLabel")
        else:
            where = "saved on this PC" if src == "file" else f"from {src[4:]}"
            self.key_var.set(f"Key {nb3_client.mask_key(key)} ({where})")
            self.key_lbl.configure(style="Key.TLabel")

    def key_dialog(self) -> None:
        top = tk.Toplevel(self)
        top.title("Gemini API key")
        top.configure(bg=PANEL)
        top.transient(self.root)
        top.resizable(False, False)
        fr = ttk.Frame(top, padding=12)
        fr.pack(fill="both", expand=True)
        ttk.Label(fr, text="Nano Banana 3 needs a Gemini API key from a Google AI Studio project with billing "
                           "enabled (paid tier). Each Generate is billed by Google.", wraplength=460,
                  justify="left").pack(anchor="w")
        ttk.Button(fr, text="Open AI Studio → API keys", takefocus=False,
                   command=lambda: open_external(AI_STUDIO_KEYS)).pack(anchor="w", pady=(6, 8))
        cur, src = nb3_client.load_api_key()
        var = tk.StringVar(value=cur if src == "file" else "")
        row = ttk.Frame(fr)
        row.pack(fill="x")
        ent = ttk.Entry(row, textvariable=var, show="•", width=52)
        bind_editor(ent, secret=True)
        ent.pack(side="left", fill="x", expand=True)
        show = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Show", variable=show, takefocus=False,
                        command=lambda: ent.configure(show="" if show.get() else "•")).pack(side="left", padx=6)
        note = (f"Saved only on this PC:\n{nb3_client.key_path()}\n(not in the tool folder, so it is never "
                "shared with the tool)")
        if src.startswith("env:"):
            note += f"\n\nCurrently using the {src[4:]} environment variable; a saved key takes priority."
        ttk.Label(fr, text=note, style="Muted.TLabel", justify="left", wraplength=460).pack(anchor="w", pady=(6, 6))
        msg = tk.StringVar()
        msg_lbl = ttk.Label(fr, textvariable=msg, wraplength=460, justify="left")
        msg_lbl.pack(anchor="w")
        bf = ttk.Frame(fr)
        bf.pack(fill="x", pady=(8, 0))

        def test():
            k = var.get().strip() or cur
            if not k:
                msg.set("Paste a key first.")
                return
            msg.set("Testing…")
            self.worker.submit(lambda: nb3_client.check_key(k),
                               lambda name: msg.set(f"OK - the key can see {name}."),
                               lambda err: msg.set(f"Failed: {err[0]}"))

        def save():
            k = var.get().strip()
            if not k:
                msg.set("Paste a key first.")
                return
            try:
                nb3_client.save_api_key(k)
            except Exception as e:
                msg.set(f"Could not save: {e}")
                return
            self.refresh_key_status()
            self.status_var.set("API key saved.")
            top.destroy()

        def forget():
            nb3_client.forget_api_key()
            var.set("")
            self.refresh_key_status()
            msg.set("Saved key removed.")

        ttk.Button(bf, text="Test", command=test).pack(side="left")
        ttk.Button(bf, text="Forget saved key", command=forget).pack(side="left", padx=6)
        ttk.Button(bf, text="Cancel", command=top.destroy).pack(side="right")
        ttk.Button(bf, text="Save", style="Accent.TButton", command=save).pack(side="right", padx=6)
        top.bind("<Return>", lambda e: (save(), "break")[1])
        top.bind("<Control-Return>", lambda e: "break")
        top.bind("<Escape>", lambda e: top.destroy())
        top.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - top.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - top.winfo_height()) // 3
        top.geometry(f"+{max(0, x)}+{max(0, y)}")
        ent.focus_set()
        top.grab_set()

    # ------------------------------------------------------------ generate
    def _ctrl_enter(self, _e=None):
        try:
            w = self.root.focus_get()
            in_main = w is not None and w.winfo_toplevel() is self.root and w.winfo_viewable()
        except (KeyError, tk.TclError):
            in_main = False
        if in_main and self.keys_active() and self.winfo_viewable():
            self.generate()
        return "break"

    def generate(self) -> None:
        if self.busy:
            self.status_var.set("Still generating…")
            return
        key, _src = nb3_client.load_api_key()
        if not key:
            self.status_var.set("Set a Gemini API key first (API key…).")
            self.key_dialog()
            return
        custom = self.description_mode()
        ppath = self.portrait.path
        rpath = "" if custom else self.reference.path
        if not ppath:
            messagebox.showinfo(TITLE, "Drop or open the GBA portrait sheet first (left panel).", parent=self.root)
            return
        for p, what in ((ppath, "portrait"), (rpath, "reference")):
            if p and not os.path.isfile(p):
                messagebox.showerror(TITLE, f"The {what} file is gone (moved or deleted?):\n{p}\n\n"
                                            "Open it again before generating.", parent=self.root)
                return
        if not custom and not rpath and not messagebox.askyesno(
                TITLE, "No reference image is loaded. Generate with the portrait only?", parent=self.root):
            return
        prompt = self.final_prompt()
        if not prompt:
            messagebox.showinfo(TITLE, "The prompt is empty.", parent=self.root)
            return
        aspect = self.aspect_var.get()
        aspect = None if aspect == ASPECT_MATCH else aspect
        size = self.size_var.get() or "1K"
        think = self.think_var.get()
        think = None if think == "default" else think
        # Freeze the displayed image and prompt before starting the worker. The
        # next edit may be in a different tab by the time the request runs.
        send_img = self.portrait.image
        padded = self.pad_var.get() and is_short_portrait(self.portrait_src.size)
        upload = self.upload_var.get()
        meta = {"model": nb3_client.MODEL, "prompt": prompt, "portrait": ppath, "reference": rpath,
                "custom_engine": self.custom_var.get(),
                "prompt_mode": "description" if custom else "reference",
                "upload_size": upload, "upload_dimensions": list(send_img.size), "padded": padded,
                "size": size, "aspect": aspect or "match", "thinking": think or "default"}
        if custom:
            meta.update(custom_prompt=self.custom_txt.get("1.0", "end-1c").strip(),
                        sheet_guidance=bool(self.guidance_var.get()))
        else:
            meta.update(portrait_desc=self.pdesc_var.get(), reference_desc=self.rdesc_var.get(),
                        changes=self.changes())

        def job():
            if padded or UPLOAD_SIZES[upload] is not None:
                imgs = [(PORTRAIT_LABEL, png_bytes(send_img), "image/png")]
            else:
                imgs = [(PORTRAIT_LABEL, *nb3_client.encode_image_file(ppath))]
            if rpath:
                imgs.append((REFERENCE_LABEL, *nb3_client.encode_image_file(rpath)))
            res = nb3_client.generate(key, prompt, imgs, aspect_ratio=aspect, image_size=size,
                                      thinking_level=think)
            return save_result(res, meta)

        self.gen += 1
        gen = self.gen
        self._set_busy(True)
        self.status_var.set(f"Generating with {nb3_client.MODEL} ({size})… this usually takes 30-90 s.")
        self.worker.submit(job, lambda r: self._on_result(gen, r), lambda err: self._on_fail(gen, err))

    def _set_busy(self, on: bool) -> None:
        self.busy = on
        if on:
            self.t_start = time.perf_counter()
            self.gen_btn.state(["disabled"])
            self.progress.pack(side="left", padx=8)
            self.progress.start(12)
            self.elapsed_lbl.pack(side="left")
            self._tick()
        else:
            self.gen_btn.state(["!disabled"])
            self.progress.stop()
            self.progress.pack_forget()
            self.elapsed_lbl.pack_forget()

    def _tick(self) -> None:
        if not self.busy:
            return
        self.elapsed_var.set(f"{time.perf_counter() - self.t_start:.0f} s")
        self.after(500, self._tick)

    def _on_result(self, gen: int, r) -> None:
        self._set_busy(False)
        path, res = r
        self.refresh_history()
        self.show_result(path)
        msg = f"Done in {res.elapsed:.0f} s - saved {os.path.basename(path)}"
        if res.source_mime != "image/png":
            msg += f" (API sent {res.source_mime}; converted to PNG)"
        if res.extra_images:
            msg += f" (+{len(res.extra_images)} more image(s) saved)"
        self.status_var.set(msg)
        if res.text:
            self.status_var.set(msg + "   Model note: " + res.text.replace("\n", " ")[:160])

    def _on_fail(self, gen: int, err) -> None:
        self._set_busy(False)
        exc, tb = err
        if isinstance(exc, nb3_client.NB3Error):
            log_error(f"Nano Banana 3 call failed ({exc.kind}, HTTP {exc.status}): {exc}\n{exc.detail[:3000]}")
            self.status_var.set(f"Generation failed: {str(exc).splitlines()[0]}")
            messagebox.showerror(TITLE, str(exc), parent=self.root)
            if exc.kind == "auth":
                self.refresh_key_status()
        else:
            log_error(tb)
            self.status_var.set(f"Error: {exc}")
            messagebox.showerror(TITLE, f"{exc}\n\nDetails were written to error.log", parent=self.root)

    def _task_error(self, err) -> None:
        exc, tb = err
        log_error(tb)
        self.status_var.set(f"Error: {exc}")

    # ------------------------------------------------------------ results / history
    def show_result(self, path: str) -> bool:
        try:
            img = load_rgba(path)
        except Exception as e:
            self.status_var.set(f"Could not open {os.path.basename(path)}: {e}")
            return False
        self.result_path = path
        self._hist_sel = path
        self.result.alt_image = None
        self.result.set_image(img, path)
        self.render_history()
        return True

    def refresh_history(self) -> None:
        try:
            files = [os.path.join(OUT_DIR, f) for f in os.listdir(OUT_DIR) if f.lower().endswith(".png")]
        except OSError:
            files = []
        files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        self._hist = files[:HISTORY_MAX]
        self._meta.clear()
        if self.result_path and not os.path.isfile(self.result_path):
            self.result_path = ""
            self.result.set_image(None)
        self.render_history()

    def _thumb(self, path: str):
        try:
            mt = os.path.getmtime(path)
        except OSError:
            return None
        hit = self._thumbs.get(path)
        if hit and hit[0] == mt:
            return hit[1]
        try:
            im = load_rgba(path)
            im.thumbnail((HIST_ROW - 8, HIST_ROW - 8), Image.BOX)
            bg = Image.new("RGBA", im.size, (44, 46, 51, 255))
            ph = ImageTk.PhotoImage(Image.alpha_composite(bg, im).convert("RGB"))
        except Exception:
            return None
        self._thumbs[path] = (mt, ph)
        return ph

    def render_history(self) -> None:
        c = self.hist_canvas
        c.delete("all")
        w = c.winfo_width()
        if not self._hist:
            c.create_text(max(10, w // 2), 30, text="No results yet.", fill=MUTED, font=("Segoe UI", 10))
            c.configure(scrollregion=(0, 0, w, 60))
            return
        for i, p in enumerate(self._hist):
            y = i * HIST_ROW
            if p == self._hist_sel:
                c.create_rectangle(0, y, w, y + HIST_ROW, fill=HOVER, outline="")
            ph = self._thumb(p)
            if ph is not None:
                c.create_image(6 + (HIST_ROW - 8) // 2, y + HIST_ROW // 2, image=ph)
            meta = self._meta.get(p)
            if meta is None:
                meta = self._meta[p] = read_meta(p)
            ts = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(p))) if os.path.exists(p) else ""
            desc = meta.get("custom_prompt") or meta.get("reference_desc") or meta.get("portrait_desc") or ""
            desc = " ".join(desc.split())
            line2 = " · ".join(x for x in (meta.get("size", ""), f"{meta['elapsed']:.0f}s"
                                            if isinstance(meta.get("elapsed"), (int, float)) else "") if x)
            tx = HIST_ROW + 6
            c.create_text(tx, y + 14, anchor="w", text=ts, fill=FG, font=("Segoe UI", 9, "bold"))
            c.create_text(tx, y + 32, anchor="w", text=desc[:60], fill=FG, font=("Segoe UI", 9),
                          width=max(40, w - tx - 6))
            c.create_text(tx, y + 52, anchor="w", text=line2 or os.path.basename(p), fill=MUTED,
                          font=("Segoe UI", 8))
            c.create_line(0, y + HIST_ROW - 1, w, y + HIST_ROW - 1, fill=BORDER)
        c.configure(scrollregion=(0, 0, w, len(self._hist) * HIST_ROW))

    def _hist_index(self, e) -> int:
        i = int(self.hist_canvas.canvasy(e.y) // HIST_ROW)
        return i if 0 <= i < len(self._hist) else -1

    def _hist_click(self, e) -> bool:
        i = self._hist_index(e)
        return i >= 0 and self.show_result(self._hist[i])

    def _hist_menu(self, e) -> None:
        if self._hist_click(e):
            self.hist_menu.tk_popup(e.x_root, e.y_root)

    def _need_result(self) -> bool:
        if not self.result_path or not os.path.isfile(self.result_path):
            self.status_var.set("No result selected yet.")
            return False
        return True

    def send_result(self) -> None:
        if self._need_result() and self.send_to_cleaner:
            self.send_to_cleaner(self.result_path)

    def use_result_as_portrait(self) -> None:
        if self._need_result():
            self.set_input("portrait", self.result_path)

    def save_result_dialog(self) -> None:
        if not self._need_result():
            return
        d = self.s.get("save_dir") or self.s.get("last_dir") or os.path.expanduser("~")
        path = filedialog.asksaveasfilename(parent=self.root, title="Save result PNG", defaultextension=".png",
                                            filetypes=[("PNG", "*.png")], initialdir=d if os.path.isdir(d) else None,
                                            initialfile=os.path.basename(self.result_path))
        if not path:
            return
        try:
            shutil.copyfile(self.result_path, path)
        except shutil.SameFileError:
            self.status_var.set("This PNG is already saved here. Choose another name to make a copy.")
            return
        except OSError as e:
            messagebox.showerror(TITLE, f"Could not save:\n{path}\n\n{e}", parent=self.root)
            return
        self.s["save_dir"] = os.path.dirname(os.path.abspath(path))
        self.status_var.set(f"Saved {os.path.basename(path)}.")

    def show_result_prompt(self) -> None:
        if not self._need_result():
            return
        meta = read_meta(self.result_path)
        if not meta:
            messagebox.showinfo(TITLE, "No prompt was recorded for this image.", parent=self.root)
            return
        info = (f"{meta.get('model', '')}  ·  {meta.get('size', '')}  ·  aspect {meta.get('aspect', '')}  ·  "
                f"thinking {meta.get('thinking', '')}\nPortrait: {meta.get('portrait', '')}\n"
                f"Reference: {meta.get('reference', '')}")
        if meta.get("text"):
            info += f"\n\nModel note: {meta['text']}"
        self._prompt_window("Prompt used", meta.get("prompt", ""), info)

    def delete_result(self) -> None:
        if not self._need_result():
            return
        p = self.result_path
        base = os.path.splitext(p)[0]
        alts = [os.path.join(OUT_DIR, f) for f in os.listdir(OUT_DIR)
                if re.fullmatch(re.escape(os.path.basename(base)) + r"_alt\d+\.png", f)] \
            if os.path.isdir(OUT_DIR) and not re.search(r"_alt\d+$", base) else []
        extra = f" and {len(alts)} alternate image(s)" if alts else ""
        if not messagebox.askyesno(TITLE, f"Delete {os.path.basename(p)}{extra} from nb3_outputs?",
                                   default="no", parent=self.root):
            return
        for f in [p, *alts, base + ".json"]:
            try:
                os.remove(f)
            except FileNotFoundError:
                pass
            except OSError as e:
                messagebox.showerror(TITLE, f"Could not delete {os.path.basename(f)}.\n\n{e}", parent=self.root)
                self.refresh_history()
                return
        self.result_path = ""
        self._hist_sel = ""
        self.result.set_image(None)
        self.refresh_history()

    def open_out_dir(self) -> None:
        os.makedirs(OUT_DIR, exist_ok=True)
        try:
            open_external(OUT_DIR)
        except Exception as e:
            self.status_var.set(f"Could not open folder: {e}")

    # ------------------------------------------------------------ misc
    def show_help(self) -> None:
        show_guide(self.root, "Portrait Maker")

    def collect_settings(self) -> dict:
        s = self.s
        s["prompt_mode"] = "description" if self.description_mode() else "reference"
        s["custom_prompt"] = self.custom_txt.get("1.0", "end-1c")
        s["sheet_guidance"] = bool(self.guidance_var.get())
        s["upload_size"] = self.upload_var.get()
        s["portrait_desc"] = self.pdesc_var.get()
        s["reference_desc"] = self.rdesc_var.get()
        s["changes"] = self.changes()
        s["template"] = self.template()
        s["aspect"] = self.aspect_var.get()
        s["size"] = self.size_var.get()
        s["thinking"] = self.think_var.get()
        s["overlay"] = bool(self.overlay_var.get())
        s["pad_short"] = bool(self.pad_var.get())
        return s

    def save_settings(self) -> None:
        save_settings(self.collect_settings())

    def confirm_close(self) -> bool:
        """False if a paid generation is still running and the user wants to keep waiting."""
        if not self.busy:
            return True
        return messagebox.askyesno(
            TITLE, "A Nano Banana 3 generation is still running. It is billed either way; if you quit "
                   "now its image is lost.\n\nQuit anyway?", icon="warning", default="no", parent=self.root)


# --------------------------------------------------------------------------
# output files
# --------------------------------------------------------------------------
_save_lock = threading.Lock()


def save_result(res: "nb3_client.NB3Result", meta: dict, out_dir: str | None = None):
    """Write the PNG (+ any extra images) and a JSON sidecar -> (png_path, res)."""
    out_dir = out_dir or OUT_DIR
    os.makedirs(out_dir, exist_ok=True)
    with _save_lock:
        stem = time.strftime("nb3_%Y%m%d_%H%M%S")
        base, n = stem, 1
        while os.path.exists(os.path.join(out_dir, base + ".png")):
            n += 1
            base = f"{stem}_{n}"
        path = os.path.join(out_dir, base + ".png")
        with open(path, "wb") as f:
            f.write(res.png)
        for i, extra in enumerate(res.extra_images, 2):
            with open(os.path.join(out_dir, f"{base}_alt{i}.png"), "wb") as f:
                f.write(extra)
    m = dict(meta)
    m.update({"created": time.strftime("%Y-%m-%d %H:%M:%S"), "elapsed": round(res.elapsed, 1),
              "source_mime": res.source_mime, "text": res.text, "interaction_id": res.interaction_id})
    try:
        with open(os.path.splitext(path)[0] + ".json", "w", encoding="utf-8") as f:
            json.dump(m, f, indent=2)
    except OSError:
        pass
    return path, res


def original_portrait_path(png_path: str) -> str | None:
    """Follow a History result back through successive edits to its portrait."""
    path = png_path
    seen = set()
    while path not in seen:
        seen.add(path)
        stem, ext = os.path.splitext(path)
        # An indexed export used as input is itself a valid palette source.
        if path != png_path and stem.endswith("_fe"):
            return path
        match = re.fullmatch(r"(nb3_\d{8}_\d{6}(?:_\d+)?)(?:_alt\d+)?(?:_fe)?", os.path.basename(stem))
        if not match:
            return path if path != png_path else None
        main = os.path.join(os.path.dirname(path), match[1] + ext)
        source = read_meta(main).get("portrait")
        if not isinstance(source, str) or not source:
            return path if path != png_path else None
        if source.startswith(("\\\\", "//")) or not os.path.isabs(source) or not os.path.isfile(source):
            return None
        path = source
    return None


def read_meta(png_path: str) -> dict:
    try:
        stem = os.path.splitext(png_path)[0]
        if not os.path.isfile(stem + ".json"):
            stem = re.sub(r"_alt\d+$", "", stem)
        with open(stem + ".json", "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}
