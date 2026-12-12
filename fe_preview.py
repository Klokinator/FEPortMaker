"""Preview tab: animate a 128x112 GBA Fire Emblem portrait sheet the way the game does.

The animation model is the one in the Fire Emblem Creation Kit's portrait preview
(ui/editors/layouts/PortraitPreview.svelte, engine/graphics/portrait.ts):

* Sheet layout (128x112): face 96x80 at (0,0), map face 32x32 at (96,16), half-closed
  eyes 32x16 at (96,48), closed eyes at (96,64), six 32x16 mouths in a 3x2 grid at y=80
  (n = 0..5 at (32*(n%3), 80+16*(n//3))): smile open, smile half, smile closed,
  plain open, plain half, plain closed.  (96,80) is the status-screen smile, (96,96) spare.
* The game shows the face with a 32x16 mouth frame pasted at the mouth box and a 32x16
  eye frame pasted at the eye box.  Both boxes sit on the 8-pixel tile grid; in a ROM the
  portrait record stores them, here they are found by matching the frames to the face.
* Ticks run at 60 per second.  Blink = 150 open, 3 half, 6 closed, 3 half.  Talk = 6 closed,
  6 half, 6 open, 6 half.  Dynamic = six 4-second scenes holding the eyes open / half /
  closed, smiling or not; each talks for two seconds, then open or half eyes blink once
  (the eyes open again after the blink - the Creation Kit leaves them half-closed).
"""
from __future__ import annotations

import math
import os
import time
import tkinter as tk
from dataclasses import dataclass
from tkinter import filedialog, ttk

import numpy as np

from fe_help import show_guide
from fe_ui import bind_wheel

SHEET_W, SHEET_H = 128, 112
FACE_W, FACE_H = 96, 80
PART_W, PART_H = 32, 16
TILE = 8
MAX_TX = (FACE_W - PART_W) // TILE      # 8
MAX_TY = (FACE_H - PART_H) // TILE      # 8
EYE_SLOTS = ((96, 48), (96, 64))        # half-closed, closed
MINI_SLOT = (96, 16, 32, 32)            # x, y, w, h
DEFAULT_EYE = (4, 3)                    # tiles; used when nothing can be detected
DEFAULT_MOUTH = (4, 6)

# sheet mouth index for [smile][closed, half, open]; None = the face as drawn
MOUTH_SLOT = ((None, 4, 3), (2, 1, 0))

BLINK = [0] * 150 + [1, 1, 1] + [2] * 6 + [1, 1, 1]
TALK = [0] * 6 + [1] * 6 + [2] * 6 + [1] * 6
DYNAMIC_SCENES = ((0, 0), (0, 1), (1, 1), (1, 0), (2, 0), (2, 1))  # (eyes held, smile)
SCENE_TICKS = 240

EYE_MODES = ("open", "half", "closed", "blink")
MOUTH_MODES = ("closed", "half", "open", "talk")
EYE_NAMES = ("eyes open", "eyes half-closed", "eyes closed")
MOUTH_NAMES = ("mouth closed", "mouth half-open", "mouth open")
PAINT_POSES = {
    "eyes": ("Half blink", "Closed eyes"),
    "mouth": ("Smile · open", "Smile · half", "Smile · closed", "Plain · open", "Plain · half", "Plain · closed"),
}


def mouth_slot(n: int) -> tuple[int, int]:
    return 32 * (n % 3), 80 + 16 * (n // 3)


@dataclass
class SheetParts:
    face: np.ndarray          # 80x96x4
    eyes: list                # [half, closed] 16x32x4
    mouths: list              # six 16x32x4
    mini: np.ndarray          # 32x32x4


def as_rgba(img) -> np.ndarray:
    a = np.asarray(img)
    if a.ndim == 2:
        a = np.stack([a] * 3, -1)
    if a.shape[2] == 3:
        a = np.concatenate([a, np.full(a.shape[:2] + (1,), 255, np.uint8)], -1)
    return np.ascontiguousarray(a[..., :4].astype(np.uint8))


def split_sheet(sheet) -> SheetParts:
    s = as_rgba(sheet)
    if s.shape[:2] != (SHEET_H, SHEET_W):
        raise ValueError(f"portrait sheets are {SHEET_W}x{SHEET_H}, this one is {s.shape[1]}x{s.shape[0]}")

    def cut(x, y, w=PART_W, h=PART_H):
        return s[y:y + h, x:x + w].copy()

    mx, my, mw, mh = MINI_SLOT
    return SheetParts(face=s[:FACE_H, :FACE_W].copy(),
                      eyes=[cut(*xy) for xy in EYE_SLOTS],
                      mouths=[cut(*mouth_slot(n)) for n in range(6)],
                      mini=cut(mx, my, mw, mh))


MIN_DRAWN = 26          # a frame with fewer drawn (non-background) pixels counts as empty


def drawn_mask(img: np.ndarray, bg_rgb=None) -> np.ndarray:
    """Pixels that are not background (not transparent, not the background colour)."""
    m = img[..., 3] > 0
    if bg_rgb is not None:
        m &= ~(img[..., :3] == np.array(bg_rgb[:3], np.uint8)).all(-1)
    return m


def is_blank(frame: np.ndarray, bg_rgb=None) -> bool:
    """Nothing (or next to nothing) was drawn in this frame: one colour, fully transparent,
    or fewer than MIN_DRAWN pixels that aren't the background colour."""
    f = frame.reshape(-1, 4)
    if not f[:, 3].any() or bool((f == f[0]).all()):
        return True
    return int(drawn_mask(frame, bg_rgb).sum()) < MIN_DRAWN


def _paste(dst: np.ndarray, part: np.ndarray, tx: int, ty: int) -> None:
    x, y = tx * TILE, ty * TILE
    dst[y:y + PART_H, x:x + PART_W] = part


def composite(parts: SheetParts, eye_xy, mouth_xy, e: int, s: int, m: int) -> np.ndarray:
    """The face the game shows for eyes e (0 open, 1 half, 2 closed), smile s (0/1) and
    mouth m (0 closed, 1 half, 2 open).  The mouth frame goes on first, the eyes over it."""
    out = parts.face.copy()
    n = MOUTH_SLOT[s][m]
    if n is not None:
        _paste(out, parts.mouths[n], *mouth_xy)
    if e > 0:
        _paste(out, parts.eyes[e - 1], *eye_xy)
    return out


def _window(face: np.ndarray, tx: int, ty: int) -> np.ndarray:
    return face[ty * TILE:ty * TILE + PART_H, tx * TILE:tx * TILE + PART_W]


def _scored(face, frames, bg_rgb, tx, ty) -> tuple[float, int]:
    """(mean over frames of the share of the frame's drawn pixels that equal the face at
    tile (tx, ty), summed abs difference).  Background pixels don't count, so a frame
    that is mostly empty can't 'match' an empty corner of the face."""
    w = _window(face, tx, ty)
    total, diff = 0.0, 0
    for f, d in frames:
        total += float(((f == w).all(-1) & d).sum()) / max(1, int(d.sum()))
        diff += int(np.abs(f.astype(np.int32) - w.astype(np.int32))[d].sum())
    return total / len(frames), diff


def _usable(frames, bg_rgb):
    return [(f, drawn_mask(f, bg_rgb)) for f in frames if not is_blank(f, bg_rgb)]


def match_score(face: np.ndarray, frames: list, tx: int, ty: int, bg_rgb=None) -> float:
    """How well the frames agree with the face at tile (tx, ty), 0..1 - most of a frame
    (hair, skin, outline round the eyes or mouth) is the face as drawn."""
    fr = _usable(frames, bg_rgb)
    return _scored(face, fr, bg_rgb, tx, ty)[0] if fr else 0.0


def _best(face: np.ndarray, frames: list, bg_rgb=None) -> tuple[int, int, float] | None:
    fr = _usable(frames, bg_rgb)
    if not fr:
        return None
    best = None
    for ty in range(MAX_TY + 1):
        for tx in range(MAX_TX + 1):
            score, diff = _scored(face, fr, bg_rgb, tx, ty)
            key = (round(score, 9), -diff)
            if best is None or key > best[0]:
                best = (key, tx, ty)
    (score, _), tx, ty = best
    return tx, ty, score


def guess_background(parts: "SheetParts"):
    """The background colour: the most common colour on the face's top and side edges."""
    f = parts.face
    edge = np.concatenate([f[0], f[:, 0], f[:, -1]])
    edge = edge[edge[:, 3] > 0]
    if not len(edge):
        return None
    cols, counts = np.unique(edge[:, :3], axis=0, return_counts=True)
    return tuple(int(v) for v in cols[counts.argmax()])


def detect_boxes(parts: SheetParts, bg_rgb=None) -> dict:
    """Where the eye and mouth boxes most likely sit (in 8-pixel tiles), with how well
    the frames match the face there (0..1).  Missing frames fall back to defaults."""
    if bg_rgb is None:
        bg_rgb = guess_background(parts)
    out = {}
    for name, frames, default in (("eyes", parts.eyes, DEFAULT_EYE), ("mouth", parts.mouths, DEFAULT_MOUTH)):
        r = _best(parts.face, frames, bg_rgb)
        if r is None or r[2] < 0.25:
            out[name] = (default[0], default[1], r[2] if r else 0.0, False)
        else:
            out[name] = (r[0], r[1], r[2], True)
    return out


def tick_sequence(eyes: str, mouth: str, smile: bool, dynamic: bool) -> list:
    """Per-tick (e, s, m) states, one loop of the animation."""
    if dynamic:
        seq = []
        for held, s in DYNAMIC_SCENES:
            for t in range(SCENE_TICKS):
                m = TALK[(t - 30) % len(TALK)] if 30 <= t < 150 else 0
                e = held
                if held == 0 and 200 <= t < 212:
                    # one blink (the Creation Kit clamps the index at 11 and so leaves the
                    # eyes half-closed until the scene ends; the game opens them again)
                    e = BLINK[150 + (t - 200)]
                if held == 1 and 200 <= t < 206:
                    e = 2
                seq.append((e, s, m))
        return seq
    s = 1 if smile else 0
    et = BLINK if eyes == "blink" else [EYE_MODES.index(eyes)]
    mt = TALK if mouth == "talk" else [MOUTH_MODES.index(mouth)]
    n = len(et) * len(mt) // math.gcd(len(et), len(mt))
    return [(et[i % len(et)], s, mt[i % len(mt)]) for i in range(n)]


def runs(seq: list) -> list:
    """[(state, ticks), ...] with repeats joined."""
    out = []
    for st in seq:
        if out and out[-1][0] == st:
            out[-1][1] += 1
        else:
            out.append([st, 1])
    return [(a, b) for a, b in out]


def describe(state) -> str:
    e, s, m = state
    return f"{EYE_NAMES[e]} · {MOUTH_NAMES[m]}" + (" · smiling" if s else "")


def step_tick(seq, tick, direction):
    """Advance by one visible pose, skipping identical timing ticks."""
    i = tick % len(seq)
    for _ in seq:
        i = (i + direction) % len(seq)
        if seq[i] != seq[tick % len(seq)]:
            return i
    return tick % len(seq)


def highlight_changes(frame, face):
    result = frame.copy()
    changed = np.any(frame != face, axis=2)
    result[changed, :3] = (frame[changed, :3].astype(int) + (255, 60, 145)) // 2
    result[changed, 3] = 255
    return result


def see_through(img: np.ndarray, bg_rgb, fill) -> np.ndarray:
    """Replace the background colour (palette colour 0, transparent in game) with fill."""
    out = img.copy()
    mask = out[..., 3] == 0
    if bg_rgb is not None:
        mask |= (out[..., :3] == np.array(bg_rgb[:3], np.uint8)).all(-1)
    out[mask, :3] = fill
    out[mask, 3] = 255
    return out


# ====================================================================== GUI
BACKDROPS = {
    "As drawn": None,
    "See-through · dark": (24, 26, 30),
    "See-through · light": (232, 232, 232),
    "See-through · dialogue blue": (40, 72, 136),
    "See-through · magenta": (255, 0, 255),
}
ZOOMS = (8, 3, 1)
SPEEDS = ("0.25×", "0.5×", "1×", "2×")
PAINT_HELP = ("Drag to keep, right-drag to remove, Shift to erase. Green dots show changes "
              "and red dots show removals.")


class LiveFace(ttk.Frame):
    """A lightweight, independent playback clock for the Sprite Cleaner."""
    def __init__(self, master):
        super().__init__(master)
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="Live face", style="Header.TLabel").pack(side="left", padx=4)
        self.pause = ttk.Button(bar, text="Pause", width=7, command=self.toggle, takefocus=False)
        self.pause.pack(side="right")
        self.smile = tk.BooleanVar()
        ttk.Checkbutton(bar, text="Smile", variable=self.smile, command=self.draw).pack(side="right", padx=6)
        self.canvas = tk.Canvas(self, bg="#181a1e", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.parts = self.source = self.shown = self.timer = None
        self.start = time.perf_counter()
        self.paused = None
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.bind("<Map>", lambda _: self._tick())
        self.bind("<Unmap>", lambda _: self._stop())

    def set_result(self, result, project):
        if result is self.source:
            return
        self.source = result
        self.parts = split_sheet(result) if result is not None else None
        if self.parts is not None:
            self.tiles = [project.frame_info[k].get("tile") or default
                          for k, default in (("eyes", DEFAULT_EYE), ("mouth", DEFAULT_MOUTH))]
        self.shown = None
        self.draw()

    def toggle(self):
        if self.paused is None:
            self.paused = time.perf_counter()
        else:
            self.start += time.perf_counter() - self.paused
            self.paused = None
        self.pause.configure(text="Play" if self.paused is not None else "Pause")
        self._tick()

    def _stop(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None

    def destroy(self):
        self._stop()
        super().destroy()

    def _tick(self):
        self._stop()
        self.draw()
        if self.paused is None and self.winfo_ismapped():
            self.timer = self.after(20, self._tick)

    def draw(self):
        from PIL import Image, ImageTk
        c = self.canvas
        w, h = c.winfo_width(), c.winfo_height()
        tick = int(((self.paused or time.perf_counter()) - self.start) * 60)
        state = (BLINK[tick % len(BLINK)], int(self.smile.get()), TALK[tick % len(TALK)])
        key = (w, h, state if self.parts is not None else None)
        if key == self.shown or not self.winfo_ismapped():
            return
        self.shown = key
        c.delete("all")
        if self.parts is None:
            c.create_text(w // 2, h // 2, text="Open a portrait to see it blink and talk", fill="#b7bcc6")
            return
        frame = composite(self.parts, *self.tiles, *state)
        z = max(1, min(w // FACE_W, h // FACE_H))
        im = Image.fromarray(frame).resize((FACE_W * z, FACE_H * z), Image.NEAREST)
        self.photo = ImageTk.PhotoImage(im, master=self)
        c.create_image(w // 2, h // 2, image=self.photo)


def _fix_text(info: dict, kind: str) -> str:
    try:
        import fe_frames
        return fe_frames.describe(info, kind)
    except Exception:
        return ""


EYE_BOX = "#3ad1ff"
MOUTH_BOX = "#ffae3a"


class PreviewTab(ttk.Frame):
    """Animated preview of a 128x112 portrait sheet at 1x / 3x / 8x.

    get_source() -> (rgba ndarray or None, background rgb or None, identity) supplies the
    Sprite Cleaner's result; a sheet can also be opened or dropped here instead."""

    def __init__(self, master, root, get_source=None, settings: dict | None = None, theme=None,
                 edit_frames=None, undo=None, redo=None):
        super().__init__(master, style="Bar.TFrame")
        self.root = root
        # edit_frames(changes: dict, undo=True, target=None) -> bool applies frame-cleanup settings to
        # the Sprite Cleaner's project (fe_frames); None = no cleanup controls work
        self.edit_frames = edit_frames
        self.history_actions = (undo, redo)
        self.get_source = get_source or (lambda: (None, None, None))
        self.settings = settings if settings is not None else {}
        opts = self.settings.setdefault("preview", {})
        self.theme = theme or {}
        self.is_visible = lambda: True

        self.parts: SheetParts | None = None
        self.before = None
        self.compare = tk.BooleanVar(value=False)
        self.highlight = tk.BooleanVar(value=False)
        self.paint_scope = tk.StringVar(value="All frames")
        self.bg_rgb = None
        self._src_arr = None         # identity of the cleaner result shown
        self._src_ident = None       # identity of the cleaner project (new one -> re-detect)
        self.file_path: str | None = None
        self.file_sheet: np.ndarray | None = None
        self._cache: dict = {}
        self._photos: dict = {}
        self._seq: list = [(0, 0, 0)]
        self._t0 = time.perf_counter()
        self._paused_tick = 0
        self._shown = None
        self._drag = None
        self._after = None
        self._quiet = False
        self._views_packed = False

        self.eyes_var = tk.StringVar(value=opts.get("eyes") if opts.get("eyes") in EYE_MODES else "blink")
        self.mouth_var = tk.StringVar(value=opts.get("mouth") if opts.get("mouth") in MOUTH_MODES else "talk")
        self.smile_var = tk.BooleanVar(value=bool(opts.get("smile", False)))
        self.dynamic_var = tk.BooleanVar(value=bool(opts.get("dynamic", True)))
        self.playing = tk.BooleanVar(value=True)
        self.speed_var = tk.StringVar(value=opts.get("speed") if opts.get("speed") in SPEEDS else "1×")
        self._clock_speed = self._speed()
        self.zoom_vars = {z: tk.BooleanVar(value=bool(opts.get(f"z{z}", True))) for z in ZOOMS}
        self.backdrop_var = tk.StringVar(value=opts.get("backdrop", "See-through · dark"))
        if self.backdrop_var.get() not in BACKDROPS:
            self.backdrop_var.set("See-through · dark")
        self.boxes_var = tk.BooleanVar(value=bool(opts.get("boxes", False)))
        self.ex = tk.IntVar(value=DEFAULT_EYE[0])
        self.ey = tk.IntVar(value=DEFAULT_EYE[1])
        self.mx = tk.IntVar(value=DEFAULT_MOUTH[0])
        self.my = tk.IntVar(value=DEFAULT_MOUTH[1])
        self.source_var = tk.StringVar(value="No portrait yet")
        self.state_var = tk.StringVar(value="")
        self.eye_match = tk.StringVar(value="")
        self.mouth_match = tk.StringVar(value="")
        self.warn_var = tk.StringVar(value="")
        self.fix_vars = {k: tk.BooleanVar(value=True) for k in ("eyes", "mouth", "blink")}
        self.fix_msg = {k: tk.StringVar(value="") for k in ("eyes", "mouth")}
        self.paint_var = tk.StringVar(value="off")
        self.fix_note = tk.StringVar(value="")
        self._paint = None           # (kind, keep mask, drop mask) while a paint drag runs
        self._box_push = None        # pending after() id: send moved boxes to the project
        self._box_push_for = None    # ...and the project they were moved on

        self._build()
        for v in (self.ex, self.ey, self.mx, self.my):
            v.trace_add("write", lambda *_: self._boxes_changed())
        for v in (self.eyes_var, self.mouth_var, self.smile_var, self.dynamic_var):
            v.trace_add("write", lambda *_: self._anim_changed())
        for v in (self.backdrop_var, *self.zoom_vars.values(), self.boxes_var, self.compare, self.highlight):
            v.trace_add("write", lambda *_: self._look_changed())
        self._anim_changed()
        self._look_changed()
        self._sync_fix_widgets()
        self._tick()

    # ------------------------------------------------------------ layout
    def _build(self) -> None:
        panel_bg = self.theme.get("PANEL", "#24272c")
        canvas_bg = self.theme.get("CANVAS_BG", "#1b1d21")
        muted = self.theme.get("MUTED", "#9aa0a6")
        self.canvas_bg = canvas_bg

        scroll = tk.Canvas(self, bg=panel_bg, highlightthickness=0, width=340)
        bar = ttk.Scrollbar(self, orient="vertical", command=scroll.yview)
        scroll.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        scroll.pack(side="right", fill="y")
        side = ttk.Frame(scroll, padding=(10, 8))
        scroll.create_window(0, 0, window=side, anchor="nw")
        def fit_side(_event):
            scroll.configure(width=side.winfo_reqwidth(), scrollregion=scroll.bbox("all"))
        side.bind("<Configure>", fit_side)
        self.side = side

        def header(text):
            ttk.Label(side, text=text, style="Header.TLabel").pack(side="top", anchor="w", pady=(10, 2))

        top = ttk.Frame(side)
        top.pack(fill="x", pady=(4, 2))
        ttk.Label(top, text="PORTRAIT", style="Header.TLabel").pack(side="left")
        ttk.Button(top, text="Help", command=lambda: show_guide(self.root, "Preview")).pack(side="right")
        ttk.Label(side, textvariable=self.source_var, wraplength=250).pack(side="top", anchor="w")
        row = ttk.Frame(side)
        row.pack(side="top", fill="x", pady=(4, 0))
        ttk.Button(row, text="Use cleaner result", command=self.use_cleaner).pack(side="left")
        ttk.Button(row, text="Open sheet…", command=self.open_dialog).pack(side="left", padx=(6, 0))

        header("ANIMATION")
        for label, var, modes in (("Eyes", self.eyes_var, EYE_MODES), ("Mouth", self.mouth_var, MOUTH_MODES)):
            r = ttk.Frame(side)
            r.pack(side="top", fill="x", pady=2)
            ttk.Label(r, text=label, width=6).pack(side="left")
            for mode in modes:
                ttk.Radiobutton(r, text=mode.capitalize(), value=mode, variable=var,
                                style="Toolbutton").pack(side="left", padx=1)
            setattr(self, f"_{label.lower()}_row", r)
        r = ttk.Frame(side)
        r.pack(side="top", fill="x", pady=(4, 2))
        ttk.Checkbutton(r, text="Smiling", variable=self.smile_var).pack(side="left")
        ttk.Checkbutton(r, text="Cycle all poses", variable=self.dynamic_var).pack(side="left", padx=(10, 0))
        r = ttk.Frame(side)
        r.pack(side="top", fill="x", pady=(4, 2))
        self.play_btn = ttk.Button(r, text="Pause", width=7, command=self.toggle_play)
        self.play_btn.pack(side="left")
        ttk.Button(r, text="Restart", command=self.restart).pack(side="left", padx=(6, 0))
        ttk.Label(r, text="Speed").pack(side="left", padx=(12, 4))
        sp = ttk.Combobox(r, textvariable=self.speed_var, values=SPEEDS,
                          width=6, state="readonly")
        sp.pack(side="left")
        sp.bind("<<ComboboxSelected>>", lambda e: self._speed_changed())
        r = ttk.Frame(side)
        r.pack(fill="x", pady=(2, 0))
        ttk.Button(r, text="‹ Previous", command=lambda: self.step(-1)).pack(side="left")
        ttk.Button(r, text="Next ›", command=lambda: self.step(1)).pack(side="left", padx=4)
        ttk.Checkbutton(r, text="Highlight changes", variable=self.highlight).pack(side="left")
        ttk.Label(side, text="Space plays or pauses   ·   ← / → step poses", foreground=muted).pack(
            anchor="w", pady=(2, 0))
        ttk.Label(side, textvariable=self.state_var, wraplength=300, foreground=muted).pack(anchor="w", pady=(4, 0))
        self.compare_btn = ttk.Checkbutton(side, text="Compare before and after cleanup", variable=self.compare)
        self.compare_btn.pack(anchor="w", pady=(4, 0))

        header("SIZE")
        r = ttk.Frame(side)
        r.pack(side="top", fill="x")
        for z in sorted(ZOOMS):
            ttk.Checkbutton(r, text=f"{z}×" + ("  (in-game)" if z == 1 else ""),
                            variable=self.zoom_vars[z]).pack(side="left", padx=(0, 10))
        r = ttk.Frame(side)
        r.pack(side="top", fill="x", pady=(4, 0))
        ttk.Label(r, text="Background").pack(side="left")
        ttk.Combobox(r, textvariable=self.backdrop_var, values=list(BACKDROPS), width=24,
                     state="readonly").pack(side="left", padx=(6, 0))

        header("EYE & MOUTH BOXES  (8-px tiles)")
        for label, vx, vy, mv, col in (("Eyes", self.ex, self.ey, self.eye_match, EYE_BOX),
                                       ("Mouth", self.mx, self.my, self.mouth_match, MOUTH_BOX)):
            r = ttk.Frame(side)
            r.pack(side="top", fill="x", pady=2)
            tk.Label(r, text="■", fg=col, bg=panel_bg).pack(side="left")
            ttk.Label(r, text=label, width=6).pack(side="left")
            for ax, v, hi in (("X", vx, MAX_TX), ("Y", vy, MAX_TY)):
                ttk.Label(r, text=ax).pack(side="left", padx=(4, 2))
                ttk.Spinbox(r, from_=0, to=hi, textvariable=v, width=3).pack(side="left")
            ttk.Label(r, textvariable=mv, foreground=muted).pack(side="left", padx=(8, 0))
        r = ttk.Frame(side)
        r.pack(side="top", fill="x", pady=(4, 0))
        ttk.Button(r, text="Auto-detect", command=self.auto_detect).pack(side="left")
        ttk.Checkbutton(r, text="Show boxes (drag to move)", variable=self.boxes_var).pack(side="left", padx=(10, 0))
        ttk.Label(side, textvariable=self.warn_var, foreground="#ffd479", wraplength=260,
                  justify="left").pack(side="top", anchor="w", pady=(6, 0))

        header("FRAME CLEANUP")
        self._fix_widgets = []
        for kind, text in (("eyes", "Stabilize around eyes"),
                           ("mouth", "Stabilize around lips")):
            cb = ttk.Checkbutton(side, text=text, variable=self.fix_vars[kind],
                                 command=lambda k=kind: self._fix_toggled(k))
            cb.pack(side="top", anchor="w", pady=(2, 0))
            ttk.Label(side, textvariable=self.fix_msg[kind], foreground=muted, wraplength=260,
                      justify="left").pack(side="top", anchor="w", padx=(22, 0))
            self._fix_widgets.append(cb)
            if kind == "eyes":
                cb = ttk.Checkbutton(side, text="Repair weak blinks",
                                     variable=self.fix_vars["blink"],
                                     command=lambda: self._fix_toggled("blink"))
                cb.pack(side="top", anchor="w", padx=(22, 0))
                self._fix_widgets.append(cb)
        r = ttk.Frame(side)
        r.pack(side="top", fill="x", pady=(6, 0))
        ttk.Label(r, text="Paint").pack(side="left")
        for val, text in (("off", "Off"), ("eyes", "Eyes"), ("mouth", "Mouth")):
            rb = ttk.Radiobutton(r, text=text, value=val, variable=self.paint_var, style="Toolbutton",
                                 command=self._paint_mode_changed)
            rb.pack(side="left", padx=1)
            self._fix_widgets.append(rb)
        b = ttk.Button(r, text="Clear", width=6, command=self.clear_paint)
        b.pack(side="left", padx=(6, 0))
        self._fix_widgets.append(b)
        r = ttk.Frame(side)
        r.pack(fill="x", pady=(4, 0))
        self.scope_box = ttk.Combobox(r, textvariable=self.paint_scope, state="disabled", width=16)
        self.scope_box.pack(side="left")
        self.scope_box.bind("<<ComboboxSelected>>", self._scope_changed)
        for label, action in zip(("Undo", "Redo"), self.history_actions):
            if action is not None:
                btn = ttk.Button(r, text=label, width=6, command=lambda fn=action: self._history(fn))
                btn.pack(side="left", padx=(4, 0))
                self._fix_widgets.append(btn)
        ttk.Label(side, textvariable=self.fix_note, foreground=muted, wraplength=260,
                  justify="left").pack(side="top", anchor="w", pady=(2, 0))

        header("MAP FACE")
        self.mini_canvas = tk.Canvas(side, width=32 * 3 + 32 + 24, height=32 * 3 + 8, bg=canvas_bg,
                                     highlightthickness=0)
        self.mini_canvas.pack(side="top", anchor="w")

        def bind_scroll(parent):
            bind_wheel(parent, lambda e, step: scroll.yview_scroll(-step, "units"))
            for child in parent.winfo_children():
                if not isinstance(child, (ttk.Spinbox, ttk.Combobox)):
                    bind_scroll(child)
        bind_scroll(side)

        self.view = tk.Frame(self, bg=self.theme.get("BG", "#1e1f22"))
        self.view.pack(side="left", fill="both", expand=True, padx=8, pady=8)
        self.view.bind("<Button-1>", lambda _: self.view.focus_set())
        self.pair = tk.Frame(self.view, bg=self.view["bg"])
        self.pair_zoom = 3
        self.pair_canvases = []
        for label in ("Before cleanup", "Cleaned"):
            col = tk.Frame(self.pair, bg=self.view["bg"])
            col.pack(side="left", fill="both", expand=True)
            tk.Label(col, text=label, bg=self.view["bg"], fg=muted,
                     font=("Segoe UI", 10, "bold")).pack(pady=5)
            c = tk.Canvas(col, width=1, height=1, bg=canvas_bg, highlightthickness=0)
            c.pack()
            self.pair_canvases.append(c)
        self.pair.bind("<Configure>", self._fit_pair)
        self.pair_canvases[0].bind("<Button-1>", lambda _: self.view.focus_set())
        self._bind_canvas(self.pair_canvases[1], lambda: self.pair_zoom)
        self.canvases: dict = {}
        self.large_zoom = 8
        self.column = tk.Frame(self.view, bg=self.view["bg"])
        for z in ZOOMS:
            f = tk.Frame(self.view if z == 8 else self.column, bg=self.view["bg"])
            label = tk.Label(f, text=f"{z}×" + ("  in-game size" if z == 1 else ""), bg=self.view["bg"],
                             fg=muted, font=("Segoe UI", 9, "bold"))
            label.pack(side="top", anchor="w")
            if z == 8:
                self.large_label = label
            c = tk.Canvas(f, width=FACE_W * z, height=FACE_H * z, bg=canvas_bg, highlightthickness=0)
            c.pack(side="top", anchor="nw")
            self._bind_canvas(c, lambda z=z: self.large_zoom if z == 8 else z)
            self.canvases[z] = (f, c)
        self.view.bind("<Configure>", self._fit_large)
        self.empty_label = tk.Label(self.view, bg=self.view["bg"], fg=muted, font=("Segoe UI", 11),
                                    justify="left", text=(
            "Nothing to preview yet.\n\nClean a portrait in the Sprite Cleaner tab, or use "
            "“Open sheet…” / drop a 128×112 portrait PNG here."))
        try:
            import fe_dnd
            fe_dnd.enable_drop([self.view, self.empty_label] + self.pair_canvases + [c for _f, c in self.canvases.values()],
                               lambda paths: self.open_path(paths[0]))
        except Exception:
            pass

    def _bind_canvas(self, canvas, zoom):
        canvas.bind("<ButtonPress-1>", lambda _: self.view.focus_set())
        for b in (1, 3):
            canvas.bind(f"<ButtonPress-{b}>", lambda e, b=b: self._press(e, zoom(), b), add="+")
            canvas.bind(f"<B{b}-Motion>", lambda e: self._motion(e, zoom()))
            canvas.bind(f"<ButtonRelease-{b}>", lambda _: self._release())

    def _fit_pair(self, event):
        self.pair_zoom = max(1, min(10, (event.width - 16) // (2 * FACE_W), (event.height - 40) // FACE_H))
        for canvas in self.pair_canvases:
            canvas.configure(width=FACE_W * self.pair_zoom, height=FACE_H * self.pair_zoom)
        self._redraw(force=True)

    def _comparing(self):
        return self.compare.get() and self.before is not None

    def _fit_large(self, event=None):
        """Reserve the smaller views and fit the largest one at an integer zoom."""
        if self._comparing() or not self.zoom_vars[8].get():
            return
        small = max((z for z in (3, 1) if self.zoom_vars[z].get()), default=0)
        width = self.view.winfo_width() - (small * FACE_W + 16 if small else 0)
        height = self.view.winfo_height() - self.large_label.winfo_reqheight()
        zoom = max(1, min(8, width // FACE_W, height // FACE_H))
        if zoom == self.large_zoom:
            return
        self.large_zoom = zoom
        self.large_label.configure(text=f"{zoom}×" + ("  fit" if zoom < 8 else ""))
        self.canvases[8][1].configure(width=FACE_W * zoom, height=FACE_H * zoom)
        if event is not None and self.parts is not None:
            self._redraw(force=True)

    def _targets(self):
        if self._comparing():
            yield self.pair_zoom, self.pair_canvases[1]
        else:
            for z in ZOOMS:
                if self.zoom_vars[z].get():
                    yield (self.large_zoom if z == 8 else z), self.canvases[z][1]

    # ------------------------------------------------------------ sources
    def project(self):
        """The Sprite Cleaner project shown (None for an opened file / nothing)."""
        if self.file_path is not None or self.parts is None:
            return None
        p = self._src_ident
        return p if hasattr(p, "frame_fix") else None

    def use_cleaner(self) -> None:
        self.file_path = None
        self.file_sheet = None
        self._src_arr = None
        self._src_ident = None
        self._poll_source(force=True)

    def open_dialog(self) -> None:
        p = filedialog.askopenfilename(parent=self, title="Open a 128×112 portrait sheet",
                                       filetypes=[("Images", "*.png *.gif *.bmp *.webp"), ("All files", "*.*")])
        if p:
            self.open_path(p)

    def open_path(self, path: str) -> bool:
        from PIL import Image
        try:
            with Image.open(path) as im:
                arr = as_rgba(im.convert("RGBA"))
            parts = split_sheet(arr)
        except Exception as ex:  # noqa: BLE001 - shown to the user
            self.warn_var.set(f"Can't preview {os.path.basename(path)}: {ex}")
            return False
        self.file_path = path
        self.file_sheet = arr
        bg = None if arr[0, 0, 3] == 0 else tuple(int(v) for v in arr[0, 0, :3])
        self._set_parts(parts, bg, redetect=True)
        self.source_var.set(f"File: {os.path.basename(path)}")
        return True

    def _poll_source(self, force: bool = False) -> None:
        if self.file_path is not None:
            return
        try:
            arr, bg, ident = self.get_source()
        except Exception:
            arr, bg, ident = None, None, None
        if arr is None:
            if self.parts is not None or force:
                self.parts = None
                self.before = None
                self._src_arr = None
                self._update_matches()
                self.source_var.set("No portrait yet - clean one in the Sprite Cleaner tab, or open a sheet.")
                self._sync_fix_widgets()
                self._clear_cache()
                self._redraw(force=True)
            return
        if arr is self._src_arr and not force:
            return
        new_project = ident is not self._src_ident
        self._src_arr = arr
        self._src_ident = ident
        try:
            parts = split_sheet(arr)
        except ValueError as ex:
            self.parts = None
            self._update_matches()
            self.warn_var.set(str(ex))
            self._redraw(force=True)
            return
        self._set_parts(parts, bg, redetect=new_project or force)
        self.source_var.set("Sprite Cleaner result (updates live)")

    def refresh_now(self) -> None:
        """Called when the tab is shown: pick up cleaner changes without waiting a tick."""
        self._poll_source()
        self._redraw(force=True)

    def _set_parts(self, parts: SheetParts, bg, redetect: bool) -> None:
        self.parts = parts
        self.bg_rgb = bg
        raw = getattr(self.project(), "before_cleanup", None)
        self.before = split_sheet(raw) if raw is not None else None
        if redetect:
            self._paint = self._drag = None
            self.paint_var.set("off")
            self.paint_scope.set("All frames")
        self._pack_views()
        self._clear_cache()
        if self.project() is not None:
            if redetect:                    # another image: a box move for the old one is void
                self._cancel_box_push()
            self._sync_from_project(force=redetect)   # the project decides its boxes
        elif redetect:
            self.auto_detect(redraw=False)
        else:
            self._update_matches()
        self._sync_fix_widgets()
        self._redraw(force=True)

    # ------------------------------------------------------------ frame cleanup
    def _sync_from_project(self, force: bool = False) -> None:
        p = self.project()
        info = getattr(p, "frame_info", None) or {}
        if self._box_push is None:          # don't undo a box move that is still on its way
            vals = []
            for kind, (vx, vy) in (("eyes", (self.ex, self.ey)), ("mouth", (self.mx, self.my))):
                t = (info.get(kind) or {}).get("tile")
                if t is not None:
                    vals.append((vx, int(t[0])))
                    vals.append((vy, int(t[1])))
            self._quiet = True
            try:
                for v, val in vals:
                    cur = self._var_int(v)
                    # an emptied field is being retyped - unless asked to reset
                    if cur != val and (cur is not None or force):
                        v.set(val)
            finally:
                self._quiet = False
        self.fix_vars["blink"].set(bool(p.frame_fix.get("blink", True)))
        for kind in ("eyes", "mouth"):
            self.fix_vars[kind].set(bool(p.frame_fix.get(kind)))
            self.fix_msg[kind].set(_fix_text(info, kind))
        self._update_matches()

    @staticmethod
    def _var_int(v):
        try:
            return int(v.get())
        except (tk.TclError, ValueError):
            return None

    def _sync_fix_widgets(self) -> None:
        ok = self.project() is not None and self.edit_frames is not None
        self.compare_btn.state(["!disabled"] if self.before is not None else ["disabled"])
        if self.before is None and self.compare.get():
            self.compare.set(False)
        for w in self._fix_widgets:
            w.state(["!disabled"] if ok else ["disabled"])
        if not ok:
            for k in ("eyes", "mouth"):
                self.fix_msg[k].set("")
            if self.paint_var.get() != "off":
                self.paint_var.set("off")
            self.fix_note.set("Works on the Sprite Cleaner result (it changes the saved sheet)."
                              if self.file_path is not None else "")
        else:
            self.fix_note.set(PAINT_HELP if self.paint_var.get() != "off" else "")
        poses = PAINT_POSES.get(self.paint_var.get(), ())
        self.scope_box.configure(values=("All frames", *poses), state="readonly" if poses and ok else "disabled")

    def _fix_toggled(self, kind: str) -> None:
        if self.project() is None or self.edit_frames is None:
            return
        want = bool(self.fix_vars[kind].get())
        if not self._edit({kind: want}):
            self.fix_vars[kind].set(not want)          # refused (cleaner busy): undo the tick
            return
        self._poll_source()

    def _paint_mode_changed(self) -> None:
        pose = "All frames"
        if not self.playing.get():
            e, s, m = self._seq[self._paused_tick % len(self._seq)]
            if self.paint_var.get() == "eyes" and e:
                pose = PAINT_POSES["eyes"][e - 1]
            if self.paint_var.get() == "mouth" and MOUTH_SLOT[s][m] is not None:
                pose = PAINT_POSES["mouth"][MOUTH_SLOT[s][m]]
        elif self.paint_var.get() != "off":
            # Painting pins a pose. Reflect that in the playback controls.
            self._paused_tick = self._current_tick()
            self.playing.set(False)
            self.play_btn.configure(text="Play")
        self.paint_scope.set(pose)
        self._sync_fix_widgets()
        self._scope_changed()

    def _scope_changed(self, _event=None):
        self._clear_cache()
        self._redraw(force=True)

    def _history(self, action):
        if self.project() is not None:
            self._cancel_box_push()
            action()
            self._poll_source(force=False)

    def _paint_key(self):
        kind = self.paint_var.get()
        poses = PAINT_POSES.get(kind, ())
        scope = self.paint_scope.get()
        return f"{kind}_{poses.index(scope)}" if scope in poses else kind

    def clear_paint(self) -> None:
        kind = self.paint_var.get()
        p = self.project()
        if p is None or self.edit_frames is None:
            return
        key = self._paint_key()
        if kind == "off":
            ch = {k: None for k in p.frame_fix if k.endswith(("_keep", "_drop"))}
        else:
            ch = {f"{key}_{action}": None for action in ("keep", "drop")}
        if any(p.frame_fix.get(k) is not None for k in ch):
            self._edit(ch)
            self._poll_source()

    def _edit(self, changes: dict) -> bool:
        """Send frame-cleanup changes to the project shown here (refused if the cleaner
        has moved on to another image meanwhile)."""
        p = self.project()
        if p is None or self.edit_frames is None:
            return False
        return bool(self.edit_frames(changes, target=p))

    def _cancel_box_push(self) -> None:
        if self._box_push is not None:
            self.after_cancel(self._box_push)
            self._box_push = None

    def _push_boxes(self, tries: int = 0) -> None:
        self._box_push = None
        p = self.project()
        if p is None or self.edit_frames is None or p is not self._box_push_for:
            return                          # the image changed since the box was moved
        eye_xy, mouth_xy = self.boxes()
        if any(self._var_int(v) is None for v in (self.ex, self.ey, self.mx, self.my)):
            return                          # a box field is being retyped: wait for a number
        info = getattr(p, "frame_info", None) or {}

        def current(key, kind):             # what the cleaner uses now (auto when unset)
            v = p.frame_fix.get(key)
            if v is None:
                v = (info.get(kind) or {}).get("tile")
            return tuple(v) if v is not None else None
        if current("eye_xy", "eyes") == eye_xy and current("mouth_xy", "mouth") == mouth_xy:
            return
        if not self._edit({"eye_xy": eye_xy, "mouth_xy": mouth_xy}):
            if tries < 40:                  # cleaner busy: try again for up to ~20 s
                self._box_push = self.after(500, lambda: self._push_boxes(tries + 1))
            else:
                self._sync_from_project(force=True)
            return
        self._poll_source()

    # ------------------------------------------------------------ boxes
    def boxes(self):
        def get(v, hi, default):
            try:
                return max(0, min(hi, int(v.get())))
            except (tk.TclError, ValueError):
                return default
        return ((get(self.ex, MAX_TX, DEFAULT_EYE[0]), get(self.ey, MAX_TY, DEFAULT_EYE[1])),
                (get(self.mx, MAX_TX, DEFAULT_MOUTH[0]), get(self.my, MAX_TY, DEFAULT_MOUTH[1])))

    def auto_detect(self, redraw: bool = True) -> None:
        if self.parts is None:
            return
        if self.project() is not None and self.edit_frames is not None:
            self._cancel_box_push()
            p = self.project()
            if p.frame_fix.get("eye_xy") is not None or p.frame_fix.get("mouth_xy") is not None:
                self._edit({"eye_xy": None, "mouth_xy": None})
                self._poll_source()
                self._sync_from_project(force=True)
            else:
                self._sync_from_project(force=True)
            if redraw:
                self._clear_cache()
                self._redraw(force=True)
            return
        d = detect_boxes(self.parts, self.bg_rgb)
        self._quiet = True
        try:
            self.ex.set(d["eyes"][0])
            self.ey.set(d["eyes"][1])
            self.mx.set(d["mouth"][0])
            self.my.set(d["mouth"][1])
        finally:
            self._quiet = False
        self._boxes_changed(redraw=redraw)

    def _update_matches(self) -> None:
        p = self.parts
        warn = []
        if p is None:
            self.eye_match.set("")
            self.mouth_match.set("")
            self.warn_var.set("")
            return
        (ex, ey), (mx, my) = self.boxes()
        bg = self.bg_rgb
        if all(is_blank(f, bg) for f in p.eyes):
            self.eye_match.set("no eye frames")
            warn.append("The half-closed / closed eye frames (right column) are empty, so blinking shows nothing.")
        else:
            self.eye_match.set(f"{match_score(p.face, p.eyes, ex, ey, bg):.0%} match")
        blank_m = [n for n, f in enumerate(p.mouths) if is_blank(f, bg)]
        if len(blank_m) == 6:
            self.mouth_match.set("no mouth frames")
            warn.append("The six mouth frames (bottom rows) are empty, so talking shows nothing.")
        else:
            self.mouth_match.set(f"{match_score(p.face, p.mouths, mx, my, bg):.0%} match")
            if blank_m:
                warn.append(f"{len(blank_m)} of the six mouth frames are empty.")
            else:
                for name, resting, half, opened in (
                    ("Plain", _window(p.face, mx, my), p.mouths[4], p.mouths[3]),
                    ("Smile", p.mouths[2], p.mouths[1], p.mouths[0]),
                ):
                    full_delta = np.any(opened != resting, axis=2).sum()
                    half_delta = np.any(half != resting, axis=2).sum()
                    if full_delta <= 2 and half_delta >= 8:
                        warn.append(f"{name} open mouth looks closed. Check the source frame.")
        self.warn_var.set(" ".join(warn))

    def _boxes_changed(self, redraw: bool = True) -> None:
        if self._quiet:
            return
        if self.project() is not None and self.edit_frames is not None:
            self._cancel_box_push()
            self._box_push_for = self.project()
            self._box_push = self.after(350, self._push_boxes)
        self._clear_cache()
        self._update_matches()
        if redraw:
            self._redraw(force=True)

    # ------------------------------------------------------------ animation
    def _speed(self) -> float:
        try:
            return float(self.speed_var.get().rstrip("×"))
        except ValueError:
            return 1.0

    def _current_tick(self) -> int:
        if not self.playing.get():
            return self._paused_tick
        return int((time.perf_counter() - self._t0) * 60 * self._clock_speed)

    def _speed_changed(self) -> None:
        tick = self._current_tick()
        self._clock_speed = self._speed()
        self._save_opts()
        self._t0 = time.perf_counter() - tick / (60 * self._speed())

    def _anim_changed(self) -> None:
        dyn = bool(self.dynamic_var.get())
        self._seq = tick_sequence(self.eyes_var.get(), self.mouth_var.get(), bool(self.smile_var.get()), dyn)
        for row in (self._eyes_row, self._mouth_row):
            for w in row.winfo_children():
                if isinstance(w, ttk.Radiobutton):
                    w.state(["disabled"] if dyn else ["!disabled"])
        self.restart()
        self._save_opts()

    def _look_changed(self) -> None:
        self._pack_views()
        self._clear_cache()            # the backdrop is baked into the cached frames
        self._save_opts()
        self._redraw(force=True)

    def _pack_views(self) -> None:
        self.pair.pack_forget()
        for z in ZOOMS:
            self.canvases[z][0].pack_forget()
        self.column.pack_forget()
        self._views_packed = True
        if self.parts is None:
            return
        if self._comparing():
            self.pair.pack(fill="both", expand=True)
            return
        small = [z for z in (3, 1) if self.zoom_vars[z].get()]
        if self.zoom_vars[8].get():
            self._fit_large()
            self.canvases[8][0].pack(side="left", anchor="nw", padx=(0, 16 if small else 0))
        for z in small:
            self.canvases[z][0].pack(side="top", anchor="nw", pady=(0, 16))
        if small:
            self.column.pack(side="left", anchor="nw")

    def _save_opts(self) -> None:
        o = self.settings.setdefault("preview", {})
        o.update(eyes=self.eyes_var.get(), mouth=self.mouth_var.get(), smile=bool(self.smile_var.get()),
                 dynamic=bool(self.dynamic_var.get()), speed=self.speed_var.get(),
                 backdrop=self.backdrop_var.get(), boxes=bool(self.boxes_var.get()),
                 **{f"z{z}": bool(v.get()) for z, v in self.zoom_vars.items()})

    def step(self, direction):
        if self.paint_var.get() != "off":
            self.paint_var.set("off")
            self._paint_mode_changed()
        self._paused_tick = step_tick(self._seq, self._current_tick(), direction)
        self.playing.set(False)
        self.play_btn.configure(text="Play")
        self._redraw(force=True)

    def toggle_play(self) -> None:
        if self.paint_var.get() != "off":
            self.paint_var.set("off")
            self._paint_mode_changed()
        if self.playing.get():
            self._paused_tick = self._current_tick()
            self.playing.set(False)
            self.play_btn.configure(text="Play")
        else:
            self._t0 = time.perf_counter() - self._paused_tick / (60 * self._speed())
            self.playing.set(True)
            self.play_btn.configure(text="Pause")
        self._redraw(force=True)

    def restart(self) -> None:
        self._t0 = time.perf_counter()
        self._paused_tick = 0
        self._redraw(force=True)

    def current_state(self):
        paint = self.paint_var.get()
        poses = PAINT_POSES.get(paint, ())
        if self.project() is not None and self.paint_scope.get() in poses:
            i = poses.index(self.paint_scope.get())
            if paint == "eyes":
                return (i + 1, 0, 0)
            return (0, int(i < 3), 2 - i % 3)
        if paint == "eyes" and self.project() is not None:
            return (2, int(bool(self.smile_var.get())), 0)        # eyes closed
        if paint == "mouth" and self.project() is not None:
            return (0, int(bool(self.smile_var.get())), 2)        # mouth open
        return self._seq[self._current_tick() % len(self._seq)]

    def _tick(self) -> None:
        self._after = None
        try:
            visible = bool(self.is_visible()) and self.winfo_ismapped()
        except tk.TclError:
            return
        if visible:
            self._poll_source()
            self._redraw()
        self._after = self.after(15 if visible else 300, self._tick)

    def destroy(self) -> None:
        if self._after is not None:
            try:
                self.after_cancel(self._after)
            except tk.TclError:
                pass
        super().destroy()

    # ------------------------------------------------------------ drawing
    def _clear_cache(self) -> None:
        self._cache.clear()
        self._photos.clear()

    def frame_image(self, state, before=False) -> np.ndarray | None:
        parts = self.before if before else self.parts
        if parts is None:
            return None
        key = (before, state)
        img = self._cache.get(key)
        if img is None:
            eye_xy, mouth_xy = self.boxes()
            img = composite(parts, eye_xy, mouth_xy, *state)
            # Plain closed uses the face in game. Expose its stored sprite
            # while editing that specific slot so all six can be corrected.
            if self._paint_key() == "mouth_5" and self.project() is not None:
                _paste(img, parts.mouths[5], *mouth_xy)
            fill = BACKDROPS.get(self.backdrop_var.get())
            if fill is not None:
                img = see_through(img, self.bg_rgb, fill)
            if self.highlight.get():
                face = parts.face if fill is None else see_through(parts.face, self.bg_rgb, fill)
                img = highlight_changes(img, face)
            self._cache[key] = img
        return img

    def _photo(self, key, arr: np.ndarray, z: int):
        from PIL import Image, ImageTk
        ph = self._photos.get((key, z))
        if ph is None:
            im = Image.fromarray(arr, "RGBA")
            if z != 1:
                im = im.resize((im.width * z, im.height * z), Image.NEAREST)
            ph = ImageTk.PhotoImage(im, master=self)
            self._photos[(key, z)] = ph
        return ph

    def _redraw(self, force: bool = False) -> None:
        if self.parts is None:
            self.pair.pack_forget()
            for z in ZOOMS:
                self.canvases[z][1].delete("all")
                self.canvases[z][0].pack_forget()
            self.column.pack_forget()
            self._views_packed = False
            self.mini_canvas.delete("all")
            if not self.empty_label.winfo_ismapped():
                self.empty_label.pack(side="top", anchor="nw", pady=20)
            self.state_var.set("")
            self._shown = None
            return
        if self.empty_label.winfo_ismapped() or not self._views_packed:
            self.empty_label.pack_forget()
            self._pack_views()
        state = self.current_state()
        if state == self._shown and not force:
            return
        self._shown = state
        img = self.frame_image(state)
        eye_xy, mouth_xy = self.boxes()
        if self._comparing():
            c = self.pair_canvases[0]
            c.delete("all")
            raw = self.frame_image(state, before=True)
            c.create_image(0, 0, anchor="nw", image=self._photo(("before", state), raw, self.pair_zoom))
        for z, c in self._targets():
            c.delete("all")
            c.create_image(0, 0, anchor="nw", image=self._photo(state, img, z))
            if self.boxes_var.get() and z >= 3:
                for (tx, ty), col in ((eye_xy, EYE_BOX), (mouth_xy, MOUTH_BOX)):
                    x, y = tx * TILE * z, ty * TILE * z
                    c.create_rectangle(x, y, x + PART_W * z - 1, y + PART_H * z - 1, outline=col,
                                       width=2 if z >= 8 else 1)
        self._draw_overlay(eye_xy, mouth_xy)
        self._draw_mini()
        if self.paint_var.get() != "off" and self.project() is not None:
            self.state_var.set(describe(state) + "   (held while painting)")
            return
        if self.playing.get():
            self.state_var.set(describe(state))
        else:
            self.state_var.set(describe(state) + f"   (paused, tick {self._paused_tick % len(self._seq)})")

    def _draw_overlay(self, eye_xy, mouth_xy) -> None:
        kind = self.paint_var.get()
        p = self.project()
        if kind not in ("eyes", "mouth") or p is None:
            return
        tx, ty = eye_xy if kind == "eyes" else mouth_xy
        info = (getattr(p, "frame_info", None) or {}).get(kind) or {}
        key = self._paint_key()
        if self._paint is not None and self._paint[0] == key:
            keep, drop = self._paint[1], self._paint[2]
        else:
            keep, drop = p.frame_fix.get(f"{key}_keep"), p.frame_fix.get(f"{key}_drop")
        same_tile = tuple(info.get("tile") or ()) == (tx, ty)
        kept = info.get("kept_any") if same_tile else None
        dropped = info.get("dropped_any") if same_tile else None
        if same_tile and key != kind and "kept_frames" in info:
            i = int(key.split("_")[1])
            kept, dropped = info["kept_frames"][i], info["dropped_frames"][i]
        for z, c in self._targets():
            if z < 3:
                continue
            ox, oy = tx * TILE * z, ty * TILE * z
            c.create_rectangle(ox, oy, ox + PART_W * z - 1, oy + PART_H * z - 1,
                               outline=EYE_BOX if kind == "eyes" else MOUTH_BOX, width=2)
            r = max(1, z // 4)
            for m, col, full in ((dropped, "#ff4040", False), (kept, "#40ff70", False),
                                 (drop, "#ff4040", True), (keep, "#40ff70", True)):
                if m is None:
                    continue
                for y, x in zip(*np.nonzero(m)):
                    x0, y0 = ox + int(x) * z, oy + int(y) * z
                    if full:
                        c.create_rectangle(x0, y0, x0 + z - 1, y0 + z - 1, outline=col)
                    else:
                        cx, cy = x0 + z // 2, y0 + z // 2
                        c.create_rectangle(cx - r, cy - r, cx + r, cy + r, fill=col, outline="")

    def _draw_mini(self) -> None:
        c = self.mini_canvas
        c.delete("all")
        mini = self.parts.mini
        fill = BACKDROPS.get(self.backdrop_var.get())
        if fill is not None:
            mini = see_through(mini, self.bg_rgb, fill)
        c.create_image(4, 4, anchor="nw", image=self._photo("mini", mini, 3))
        c.create_image(32 * 3 + 16, 4 + 32, anchor="nw", image=self._photo("mini", mini, 1))

    # ------------------------------------------------------------ dragging boxes
    def _paint_at(self, ev, z: int) -> None:
        key, keep, drop, mode = self._paint
        kind = key.split("_")[0]
        tx, ty = self.boxes()[0 if kind == "eyes" else 1]
        x, y = int(ev.x // z) - tx * TILE, int(ev.y // z) - ty * TILE
        if not (0 <= x < PART_W and 0 <= y < PART_H):
            return
        if mode == "keep":
            keep[y, x], drop[y, x] = True, False
        elif mode == "drop":
            keep[y, x], drop[y, x] = False, True
        else:
            keep[y, x] = drop[y, x] = False
        self._redraw(force=True)

    def _press(self, ev, z: int, button: int = 1) -> None:
        kind = self.paint_var.get()
        p = self.project()
        if kind in ("eyes", "mouth") and p is not None and z >= 3:
            key = self._paint_key()
            def mask(name):
                m = p.frame_fix.get(f"{key}_{name}")
                return m.copy() if m is not None else np.zeros((PART_H, PART_W), bool)
            erase = bool(ev.state & 0x0001)              # Shift: rub out
            self._paint = (key, mask("keep"), mask("drop"),
                           "erase" if erase else ("keep" if button == 1 else "drop"))
            self._drag = None
            self._paint_at(ev, z)
            return
        if button != 1:
            return
        if self.parts is None or not self.boxes_var.get() or z < 3:
            self._drag = None
            return
        px, py = ev.x / z, ev.y / z
        eye_xy, mouth_xy = self.boxes()
        hits = []
        for part, (tx, ty) in (("eyes", eye_xy), ("mouth", mouth_xy)):
            bx, by = tx * TILE, ty * TILE
            if bx <= px < bx + PART_W and by <= py < by + PART_H:
                hits.append((abs(px - bx - PART_W / 2) + abs(py - by - PART_H / 2), part, px - bx, py - by))
        if not hits:
            self._drag = None
            return
        _, part, ox, oy = min(hits)
        self._drag = (part, ox, oy)

    def _motion(self, ev, z: int) -> None:
        if self._paint is not None:
            if z >= 3:
                self._paint_at(ev, z)
            return
        if not self._drag:
            return
        part, ox, oy = self._drag
        tx = max(0, min(MAX_TX, round((ev.x / z - ox) / TILE)))
        ty = max(0, min(MAX_TY, round((ev.y / z - oy) / TILE)))
        vx, vy = (self.ex, self.ey) if part == "eyes" else (self.mx, self.my)
        cur = self.boxes()[0 if part == "eyes" else 1]
        if cur != (tx, ty):
            self._quiet = True
            vx.set(tx)
            self._quiet = False
            vy.set(ty)

    def _release(self) -> None:
        self._drag = None
        if self._paint is None:
            return
        kind, keep, drop, _mode = self._paint
        self._paint = None
        p = self.project()
        if p is None or self.edit_frames is None:
            return
        new = {f"{kind}_keep": keep if keep.any() else None,
               f"{kind}_drop": drop if drop.any() else None}

        def same(a, b):
            a = a if a is not None else np.zeros((PART_H, PART_W), bool)
            b = b if b is not None else np.zeros((PART_H, PART_W), bool)
            return np.array_equal(a, b)
        if all(same(p.frame_fix.get(k), v) for k, v in new.items()):
            self._redraw(force=True)                   # nothing changed: no undo step
            return
        if self._edit(new):
            self.fix_note.set(PAINT_HELP)
        else:
            busy = "The cleaner is busy - paint that stroke again in a moment."
            self.fix_note.set(busy)

            def restore():
                if self.fix_note.get() == busy:
                    self._sync_fix_widgets()
            self.after(2500, restore)
        self._poll_source()
        self._redraw(force=True)
