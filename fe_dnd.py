"""Drag and drop of files from Explorer (and other apps) into Tk widgets.

Uses tkinterdnd2 (bundles the tkdnd Tcl extension).  Everything degrades
gracefully: without the package the app still runs, just without drops.
"""
from __future__ import annotations

import os
import tkinter as tk
from urllib.request import url2pathname

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAVE_DND = True
except Exception:  # pragma: no cover - package missing
    DND_FILES = "DND_Files"
    TkinterDnD = None
    HAVE_DND = False

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


def make_root() -> tuple[tk.Tk, bool]:
    """A Tk root with drag-and-drop support when available -> (root, dnd_ok)."""
    if HAVE_DND:
        try:
            return TkinterDnD.Tk(), True
        except Exception:
            pass
    return tk.Tk(), False


def parse_drop(widget: tk.Misc, data: str) -> list[str]:
    """tkdnd file list ('{C:/a b/c.png} C:/d.png') -> existing file paths."""
    if not data:
        return []
    try:
        items = list(widget.tk.splitlist(data))
    except tk.TclError:
        items = [data]
    out = []
    for it in items:
        p = str(it).strip().strip('"')
        if p.lower().startswith("file:///"):
            p = url2pathname(p[7:])
        if p and os.path.isfile(p):
            out.append(os.path.normpath(p))
    return out


def image_paths(paths: list[str]) -> list[str]:
    return [p for p in paths if p.lower().endswith(IMAGE_EXTS)]


def enable_drop(widgets, on_paths, highlight=None) -> bool:
    """Make each widget a drop target for files.  on_paths(list_of_paths) gets the
    dropped image files (non-images are ignored).  highlight(bool) is called on
    drag enter / leave so the target can light up.  Returns False without dnd."""
    if not HAVE_DND:
        return False
    if isinstance(widgets, tk.Misc):
        widgets = [widgets]
    ok = False
    for w in widgets:
        if not hasattr(w, "drop_target_register"):
            continue
        try:
            w.drop_target_register(DND_FILES)
        except (tk.TclError, AttributeError):
            continue
        ok = True

        def on_drop(e, w=w):
            if highlight:
                highlight(False)
            paths = image_paths(parse_drop(w, e.data))
            if paths:
                w.after_idle(lambda: on_paths(paths))
            return e.action

        def on_enter(e):
            if highlight:
                highlight(True)
            return e.action

        def on_leave(e):
            if highlight:
                highlight(False)
            return e.action

        w.dnd_bind("<<Drop>>", on_drop)
        w.dnd_bind("<<DropEnter>>", on_enter)
        w.dnd_bind("<<DropPosition>>", lambda e: e.action)
        w.dnd_bind("<<DropLeave>>", on_leave)
    return ok
