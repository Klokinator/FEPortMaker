"""Keyboard and context-menu behaviour for Portrait Maker prompt fields."""
import tkinter as tk
import time


class _EntryHistory:
    """ttk.Entry lacks Text's undo stack. Record one replacement per event."""

    def __init__(self, entry, variable):
        self.entry = entry
        self.variable = variable
        self.undo = []
        self.redo = []
        self.value = variable.get()
        self.pending = None
        self.restoring = False
        self.last_insert = None
        variable.trace_add("write", self._changed)

    def _changed(self, *_):
        # Replacing a selection causes both a delete and an insert.
        if not self.restoring and self.pending is None:
            self.pending = self.entry.after_idle(self._record)

    def _record(self):
        self.pending = None
        value = self.variable.get()
        if value == self.value:
            return
        end = self.entry.index("insert")
        start = end - 1
        typed = (start >= 0 and len(value) == len(self.value) + 1
                 and value[:start] + value[end:] == self.value)
        now = time.monotonic()
        if not (typed and self.last_insert and start == self.last_insert[0]
                and now - self.last_insert[1] < 0.75):
            self.undo.append(self.value)
            del self.undo[:-100]
        self.last_insert = (end, now) if typed else None
        self.value = value
        self.redo.clear()

    def restore(self, redo):
        if self.pending is not None:
            self.entry.after_cancel(self.pending)
            self._record()
        source, target = (self.redo, self.undo) if redo else (self.undo, self.redo)
        if source:
            target.append(self.value)
            self.value = source.pop()
            self.last_insert = None
            self.restoring = True
            try:
                self.variable.set(self.value)
                self.entry.selection_clear()
                self.entry.icursor("end")
                self.entry.xview_moveto(1)
            finally:
                self.restoring = False
        return "break"


def bind_editor(widget, *, variable=None, readonly=False, secret=False):
    """Use native clipboard events. Never put a key in the prompt undo history."""
    multiline = isinstance(widget, tk.Text)
    history = _EntryHistory(widget, variable) if variable is not None and not secret else None

    def select_all(_event=None):
        if multiline:
            # Tk's default selection includes a synthetic final newline.
            widget.tag_add("sel", "1.0", "end-1c")
            widget.mark_set("insert", "end-1c")
        else:
            widget.selection_range(0, "end")
            widget.icursor("end")
        return "break"

    def traverse(event):
        target = widget.tk_focusPrev() if event.state & 1 else widget.tk_focusNext()
        if target:
            target.focus_set()
        return "break"

    for seq in ("<Control-a>", "<Control-A>", "<<SelectAll>>"):
        widget.bind(seq, select_all)
    if multiline:
        widget.bind("<Tab>", traverse)
        widget.bind("<Shift-Tab>", traverse)
        if widget.tk.call("tk", "windowingsystem") == "x11":
            widget.bind("<ISO_Left_Tab>", traverse)
            if not readonly:
                # Tk on X11 normally inserts the clipboard beside selected text.
                def paste_selection(_):
                    if not widget.tag_ranges("sel"):
                        return None
                    try:
                        text = widget.tk.call("::tk::GetSelection", widget, "CLIPBOARD")
                    except tk.TclError:
                        return "break"
                    widget.edit_separator()
                    widget.replace("sel.first", "sel.last", text)
                    widget.edit_separator()
                    widget.see("insert")
                    return "break"

                widget.bind("<<Paste>>", paste_selection)
    if history:
        widget.bind("<<Undo>>", lambda _: history.restore(False))
        widget.bind("<<Redo>>", lambda _: history.restore(True))
    if not readonly and not secret:
        def redo(_):
            widget.event_generate("<<Redo>>")
            return "break"
        # X11 maps Ctrl+Y to paste the selection on some Tk versions.
        widget.bind("<Control-y>", redo)
        widget.bind("<Control-Shift-Z>", redo)
        widget.bind("<Control-Shift-z>", redo)

    menu = tk.Menu(widget, tearoff=False)

    def popup(event):
        widget.focus_set()
        menu.delete(0, "end")
        selected = bool(widget.tag_ranges("sel")) if multiline else widget.selection_present()

        def item(label, action, key, enabled=True):
            menu.add_command(label=label, accelerator="Ctrl+" + key,
                             state="normal" if enabled else "disabled",
                             command=lambda: widget.event_generate("<<" + action + ">>"))

        if not readonly and not secret:
            for label, key in (("Undo", "Z"), ("Redo", "Y")):
                available = (bool(getattr(history, label.lower())) if history else
                             bool(int(widget.tk.call(widget, "edit", "can" + label.lower()))))
                item(label, label, key, available)
            menu.add_separator()
        if not readonly and not secret:
            item("Cut", "Cut", "X", selected)
        if not secret:
            item("Copy", "Copy", "C", selected)
        if not readonly:
            item("Paste", "Paste", "V")
        menu.add_separator()
        item("Select All", "SelectAll", "A")
        if event.type == tk.EventType.KeyPress:
            x, y = widget.winfo_rootx() + 10, widget.winfo_rooty() + 15
        else:
            x, y = event.x_root, event.y_root
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
        return "break"

    for seq in ("<Button-3>", "<Shift-F10>", "<KeyPress-Menu>"):
        widget.bind(seq, popup)
