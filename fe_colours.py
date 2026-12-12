"""Colour picker window for the Sprite Cleaner.

Gives one role colours of your own instead of a game ramp: click pixels of
the portrait, the original render, the Portrait Maker's reference image or
any other image (open / drag it in) to fill the role's colour slots, or drag
a box over an area (e.g. the hair in the reference) to take that many
representative colours from it at once.  A slot can also be edited with the
system colour chooser.  Colours are snapped to GBA 15-bit colour by default.
"""
from __future__ import annotations

import math
import os
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

import numpy as np
from PIL import Image, ImageTk

from fe_ui import ACCENT, BORDER, CANVAS_BG, FG, MUTED, PANEL, bind_wheel, ensure_rgba, hex_of, log_error
import fe_image
import fe_dnd
import fe_portrait

VIEW_W, VIEW_H = 600, 470
SLOT = 36
OPEN_LABEL = "Open another image…"


def _load_file(path: str) -> np.ndarray:
    """RGBA uint8 array of an image file (same loader as Open…)."""
    return ensure_rgba(fe_image.load_image(path))


class ColourPicker(tk.Toplevel):
    """Non-modal picker for one role.  On Apply it calls
    app.apply_custom_colours(role_name, colours, snap)."""

    def __init__(self, app, role_name: str, initial_source: str | None = None):
        super().__init__(app.root)
        self.app = app
        self.role_name = role_name
        self.project = app.project
        r = app.project.role(role_name)
        self.label = r.label
        self.n = max(1, int(r.count))
        cur = [tuple(int(v) for v in c) for c in (r.ramp or [])[: self.n]]
        self.colors: list = cur + [None] * (self.n - len(cur))
        self.slot = 0
        self.arr: np.ndarray | None = None      # RGBA uint8 of the current source
        self.photo = None
        self.scale = 1.0
        self.off = [0.0, 0.0]
        self._press = None
        self._pan = None
        self._rect_id = None
        self.title(f"Pick colours - {r.label} ({self.n} colour{'s' if self.n != 1 else ''})")
        self.configure(bg=PANEL)
        self.transient(app.root)
        self.resizable(False, False)
        self._build()
        self._sources = self._source_list()
        self.src_cb.configure(values=[s[0] for s in self._sources] + [OPEN_LABEL])
        pick = 0
        if initial_source:
            for i, (lbl, _k, _v) in enumerate(self._sources):
                if _k == initial_source:
                    pick = i
        self.src_var.set(self._sources[pick][0])
        self._load_source(pick)
        self._draw_slots()
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Return>", lambda e: self.apply())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        fe_dnd.enable_drop([self.canvas], self._on_drop)
        self.after(10, self._place)

    # ------------------------------------------------------------ layout
    def _place(self):
        try:
            self.update_idletasks()
            rx, ry = self.app.root.winfo_rootx(), self.app.root.winfo_rooty()
            rw = self.app.root.winfo_width()
            w = self.winfo_width()
            self.geometry(f"+{max(0, rx + rw - w - 420)}+{max(0, ry + 60)}")
            self.lift()
            self.focus_set()
        except tk.TclError:
            pass

    def _build(self):
        top = ttk.Frame(self, padding=(8, 8, 8, 4))
        top.pack(side="top", fill="x")
        ttk.Label(top, text="Pick from:").pack(side="left")
        self.src_var = tk.StringVar()
        self.src_cb = ttk.Combobox(top, textvariable=self.src_var, state="readonly", width=44, takefocus=False)
        self.src_cb.pack(side="left", padx=6)
        self.src_cb.bind("<<ComboboxSelected>>", self._on_source)
        self.hover_var = tk.StringVar()
        self.hover_sw = tk.Canvas(top, width=18, height=18, highlightthickness=1, highlightbackground=BORDER,
                                  bg=PANEL)
        self.hover_sw.pack(side="right")
        ttk.Label(top, textvariable=self.hover_var, width=9, anchor="e").pack(side="right", padx=4)

        self.canvas = tk.Canvas(self, width=VIEW_W, height=VIEW_H, bg=CANVAS_BG, highlightthickness=1,
                                highlightbackground=BORDER, cursor="crosshair")
        self.canvas.pack(side="top", padx=8)
        c = self.canvas
        c.bind("<ButtonPress-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_drag)
        c.bind("<ButtonRelease-1>", self._on_release)
        c.bind("<Motion>", self._on_motion)
        c.bind("<Leave>", lambda e: (self.hover_var.set(""), self.hover_sw.configure(bg=PANEL)))
        bind_wheel(c, self._on_wheel)
        for b in ("<ButtonPress-2>", "<ButtonPress-3>"):
            c.bind(b, self._pan_start)
        for b in ("<B2-Motion>", "<B3-Motion>"):
            c.bind(b, self._pan_move)
        c.bind("<Double-Button-3>", lambda e: self._fit())

        ttk.Label(self, style="Muted.TLabel", justify="left", text=(
            "Click: put that colour in the selected slot (then the next slot is selected).\n"
            "Drag a box: fill every slot from that area (e.g. drag over the hair).\n"
            "Wheel: zoom   Right-drag: pan   Right double-click: fit   Drop an image here to pick from it."
        )).pack(side="top", anchor="w", padx=10, pady=(4, 2))

        sf = ttk.Frame(self, padding=(8, 2))
        sf.pack(side="top", fill="x")
        ttk.Label(sf, text=f"{self.label} colours (dark → light after Apply):").pack(side="top", anchor="w")
        self.slots = tk.Canvas(sf, height=SLOT + 18, bg=PANEL, highlightthickness=0)
        self.slots.pack(side="top", fill="x", pady=(2, 0))
        self.slots.bind("<Button-1>", self._slot_click)
        self.slots.bind("<Double-Button-1>", self._slot_chooser)
        self.slots.bind("<Button-3>", self._slot_chooser)
        ttk.Label(sf, style="Muted.TLabel",
                  text="Click a slot to select it · double/right-click a slot: colour chooser").pack(
            side="top", anchor="w")

        bf = ttk.Frame(self, padding=(8, 6, 8, 8))
        bf.pack(side="top", fill="x")
        self.snap_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(bf, text="Snap to GBA colours (15-bit)", variable=self.snap_var, takefocus=False,
                        command=self._draw_slots).pack(side="left")
        ttk.Button(bf, text="Cancel", command=self.destroy, takefocus=False).pack(side="right")
        ttk.Button(bf, text="Apply", style="Accent.TButton", command=self.apply, takefocus=False).pack(
            side="right", padx=6)

    # ------------------------------------------------------------ sources
    def _source_list(self):
        """[(label, key, loader)] of the images that can be picked from."""
        out = []
        p = self.app.project
        out.append(("This portrait (downscaled 128×112)", "small", lambda: p.small))
        if self.app.original is not None:
            name = os.path.basename(self.app.image_path or "") or "image"
            out.append((f"Original render ({name})", "original", lambda: self.app.original))
        try:
            ref = self.app.reference_path() or ""
        except Exception:
            ref = ""
        if ref and os.path.isfile(ref):
            out.append((f"Reference ({os.path.basename(ref)})", "reference", lambda: _load_file(ref)))
        return out

    def _on_source(self, _e=None):
        lbl = self.src_var.get()
        if lbl == OPEN_LABEL:
            d = self.app.settings.get("save_dir") or ""
            path = filedialog.askopenfilename(
                parent=self, title="Pick colours from image",
                initialdir=d if os.path.isdir(d) else None,
                filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"), ("All files", "*.*")])
            if path:
                self._add_file(path)
            else:
                self.src_var.set(self._current_label)
            return
        for i, (l, _k, _v) in enumerate(self._sources):
            if l == lbl:
                self._load_source(i)
                return

    def _add_file(self, path: str):
        label = f"Image ({os.path.basename(path)})"
        for i, (l, k, _v) in enumerate(self._sources):
            if k == path:
                self.src_var.set(l)
                self._load_source(i)
                return
        self._sources.append((label, path, lambda p=path: _load_file(p)))
        self.src_cb.configure(values=[s[0] for s in self._sources] + [OPEN_LABEL])
        self.src_var.set(label)
        self._load_source(len(self._sources) - 1)

    def _on_drop(self, paths):
        if paths:
            self._add_file(paths[0])

    def _load_source(self, i: int):
        label, _key, loader = self._sources[i]
        try:
            self.arr = np.ascontiguousarray(ensure_rgba(np.asarray(loader())), np.uint8)
        except Exception as e:
            log_error(f"colour picker could not load {label}: {e}")
            messagebox.showerror("Pick colours", f"Could not open that image:\n\n{e}", parent=self)
            if getattr(self, "_current_label", None):
                self.src_var.set(self._current_label)
            return
        self._current_label = label
        self.src_var.set(label)
        self._fit()

    # ------------------------------------------------------------ view
    def _fit(self):
        if self.arr is None:
            return
        h, w = self.arr.shape[:2]
        s = min(VIEW_W / w, VIEW_H / h)
        if s >= 1:
            s = float(math.floor(s))
        self.scale = s
        self.off = [(VIEW_W - w * s) / 2, (VIEW_H - h * s) / 2]
        self._render()

    def _render(self):
        c = self.canvas
        c.delete("img")
        if self.arr is None:
            return
        h, w = self.arr.shape[:2]
        s, (ox, oy) = self.scale, self.off
        x0 = max(0, int(math.floor(-ox / s)))
        y0 = max(0, int(math.floor(-oy / s)))
        x1 = min(w, int(math.ceil((VIEW_W - ox) / s)))
        y1 = min(h, int(math.ceil((VIEW_H - oy) / s)))
        if x1 <= x0 or y1 <= y0:
            return
        crop = Image.fromarray(self.arr[y0:y1, x0:x1])
        dw, dh = max(1, round((x1 - x0) * s)), max(1, round((y1 - y0) * s))
        crop = crop.resize((dw, dh), Image.NEAREST if s >= 1 else Image.BOX)
        bg = Image.new("RGBA", crop.size, CANVAS_BG)
        bg.alpha_composite(crop)
        self.photo = ImageTk.PhotoImage(bg)
        c.create_image(round(ox + x0 * s), round(oy + y0 * s), anchor="nw", image=self.photo, tags="img")
        c.tag_lower("img")

    def _img_xy(self, cx, cy):
        s, (ox, oy) = self.scale, self.off
        return (cx - ox) / s, (cy - oy) / s

    def _sample(self, cx, cy):
        """Colour under the canvas point: median of the source pixels one screen
        pixel covers (steadier on noisy / JPEG renders); None off the image or
        on transparent pixels."""
        if self.arr is None:
            return None
        h, w = self.arr.shape[:2]
        ix, iy = self._img_xy(cx, cy)
        if not (0 <= ix < w and 0 <= iy < h):
            return None
        rad = max(0, int(round(0.5 / self.scale)))
        x, y = int(ix), int(iy)
        blk = self.arr[max(0, y - rad): y + rad + 1, max(0, x - rad): x + rad + 1].reshape(-1, 4)
        blk = blk[blk[:, 3] >= 128]
        if len(blk) == 0:
            return None
        return tuple(int(v) for v in np.median(blk[:, :3], 0).round())

    def _on_wheel(self, e, step):
        if self.arr is None:
            return
        f = 1.25 if step > 0 else 0.8
        ns = min(64.0, max(0.05, self.scale * f))
        ix, iy = self._img_xy(e.x, e.y)
        self.scale = ns
        self.off = [e.x - ix * ns, e.y - iy * ns]
        self._render()

    def _pan_start(self, e):
        self._pan = (e.x, e.y, list(self.off))

    def _pan_move(self, e):
        if self._pan is None:
            return
        x, y, off = self._pan
        self.off = [off[0] + e.x - x, off[1] + e.y - y]
        self._render()

    # ------------------------------------------------------------ picking
    def _on_motion(self, e):
        c = self._sample(e.x, e.y)
        if c is None:
            self.hover_var.set("")
            self.hover_sw.configure(bg=PANEL)
        else:
            self.hover_var.set(hex_of(c).upper())
            self.hover_sw.configure(bg=hex_of(c))

    def _on_press(self, e):
        self._press = (e.x, e.y)

    def _on_drag(self, e):
        if self._press is None:
            return
        x0, y0 = self._press
        if abs(e.x - x0) + abs(e.y - y0) < 5:
            return
        if self._rect_id is None:
            self._rect_id = self.canvas.create_rectangle(x0, y0, e.x, e.y, outline=ACCENT, width=2, dash=(4, 2))
        else:
            self.canvas.coords(self._rect_id, x0, y0, e.x, e.y)
        self._on_motion(e)

    def _on_release(self, e):
        if self._press is None:
            return
        x0, y0 = self._press
        self._press = None
        if self._rect_id is not None:
            self.canvas.delete(self._rect_id)
            self._rect_id = None
            self._take_area(x0, y0, e.x, e.y)
            return
        c = self._sample(e.x, e.y)
        if c is None:
            self.bell()
            return
        self.colors[self.slot] = c
        self.slot = (self.slot + 1) % self.n
        self._draw_slots()

    def _take_area(self, cx0, cy0, cx1, cy1):
        if self.arr is None:
            return
        h, w = self.arr.shape[:2]
        ax0, ay0 = self._img_xy(min(cx0, cx1), min(cy0, cy1))
        ax1, ay1 = self._img_xy(max(cx0, cx1), max(cy0, cy1))
        x0, y0 = max(0, int(math.floor(ax0))), max(0, int(math.floor(ay0)))
        x1, y1 = min(w, int(math.ceil(ax1))), min(h, int(math.ceil(ay1)))
        if x1 <= x0 or y1 <= y0:
            self.bell()
            return
        px = self.arr[y0:y1, x0:x1].reshape(-1, 4)
        px = px[px[:, 3] >= 128][:, :3]
        if len(px) > 200_000:                      # big reference crops: subsample (deterministic)
            px = px[:: int(math.ceil(len(px) / 200_000))]
        if len(px) == 0:
            self.bell()
            return
        cols = fe_portrait.colors_from_pixels(px, self.n, snap=False)
        if not cols:
            return
        self.colors = list(cols) + [None] * (self.n - len(cols))
        self.slot = 0
        self._draw_slots()

    # ------------------------------------------------------------ slots
    def _shown(self, c):
        if c is None:
            return None
        return fe_portrait.snap15(c) if self.snap_var.get() else tuple(c)

    def _draw_slots(self):
        s = self.slots
        s.delete("all")
        for i, c in enumerate(self.colors):
            x = 2 + i * (SLOT + 8)
            sel = i == self.slot
            col = self._shown(c)
            if col is None:
                s.create_rectangle(x, 2, x + SLOT, 2 + SLOT, outline=MUTED, dash=(3, 2), fill=PANEL)
                s.create_text(x + SLOT / 2, 2 + SLOT / 2, text=str(i + 1), fill=MUTED)
            else:
                s.create_rectangle(x, 2, x + SLOT, 2 + SLOT, fill=hex_of(col), outline=BORDER)
                s.create_text(x + SLOT / 2, SLOT + 10, text=hex_of(col).upper()[1:], fill=FG,
                              font=("Segoe UI", 7))
            if sel:
                s.create_rectangle(x - 2, 0, x + SLOT + 2, 4 + SLOT, outline=ACCENT, width=2)

    def _slot_at(self, e) -> int:
        i = int((e.x - 2) // (SLOT + 8))
        return i if 0 <= i < self.n and (e.x - 2) - i * (SLOT + 8) <= SLOT else -1

    def _slot_click(self, e):
        i = self._slot_at(e)
        if i >= 0:
            self.slot = i
            self._draw_slots()

    def _slot_chooser(self, e):
        i = self._slot_at(e)
        if i < 0:
            return
        self.slot = i
        self._draw_slots()
        init = self._shown(self.colors[i]) or (128, 128, 128)
        res = colorchooser.askcolor(color=hex_of(init), parent=self, title=f"{self.label} colour {i + 1}")
        if res and res[0]:
            self.colors[i] = tuple(int(round(v)) for v in res[0])
            self._draw_slots()

    # ------------------------------------------------------------ apply
    def apply(self):
        cols = [c for c in self.colors if c is not None]
        if not cols:
            self.bell()
            return
        try:
            ok = self.app.apply_custom_colours(self.role_name, cols, bool(self.snap_var.get()),
                                               project=self.project)
        except Exception as e:
            log_error(f"apply_custom_colours failed: {e}")
            ok = False
        if ok:
            self.destroy()
