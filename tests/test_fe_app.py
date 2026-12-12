"""Offline desktop smoke test. Run with the app's Python on a Tk desktop."""
import base64
import io
import json
import os
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.fspath(ROOT))
import fe_app
import fe_preview
import nb3_client
import nb3_tab


def close_test_window(root):
    # Worker polls belong to this Tk interpreter, not the next test window.
    for handle in root.tk.call("after", "info"):
        # Cancel the timer only. Its owning widget deletes the callback.
        root.tk.call("after", "cancel", handle)
    root.destroy()


def make_inputs(folder):
    """Synthetic sheet and enlarged reference for offline tests in a fresh clone."""
    from test_fe_frames import PAL, add_animation, face_sheet
    sheet = np.array(PAL, np.uint8)[add_animation(face_sheet())]
    small = Image.fromarray(sheet)
    source = Path(folder) / "sheet.png"
    ref = Path(folder) / "render.jpg"
    small.save(source)
    square = Image.new("RGB", (128, 128), PAL[0])
    square.paste(small)
    square.resize((512, 512), Image.Resampling.NEAREST).save(ref, quality=98)
    return source, ref


def test_cleaner_to_preview():
    root = tk.Tk()
    root.withdraw()
    root.attributes("-alpha", 0)
    errors = []
    temp = tempfile.TemporaryDirectory()
    source, render = make_inputs(temp.name)

    def pump():
        root.update()
        if errors:
            raise errors[0]

    try:
        with patch.object(nb3_tab, "load_settings", return_value=dict(nb3_tab.DEFAULTS)), \
             patch.object(nb3_tab, "OUT_DIR", temp.name), \
             patch.object(nb3_client, "load_api_key", return_value=("", "")), \
             patch.object(fe_app, "load_fe_settings", return_value=dict(fe_app.DEFAULT_SETTINGS)):
            app, _, tabs = fe_app.build_main_window(root)
        root.report_callback_exception = lambda _type, err, _trace: errors.append(err)
        root.geometry("1366x768+0+0")
        tabs.select(1)
        root.deiconify()
        app.open_path(str(render))
        deadline = time.monotonic() + 15
        while not app.is_ready():
            pump()
            assert time.monotonic() < deadline, app.status_var.get()
            time.sleep(0.01)
        pump()
        p = app.project
        assert app.live.winfo_ismapped() and app.live.photo
        assert all(r.lock == "image" for r in p.roles)
        assert all(r.ramp == p.image_colors(r.name) for r in p.roles if r.count)
        app.use_game_ramps(all_roles=True)
        assert all(r.lock is None for r in p.roles)
        app.undo()
        assert all(r.lock == "image" for r in p.roles)
        before = app.result.copy()
        sample = str(source)
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "nb3_20260601_121500"
            first = base.with_suffix(".png")
            first.touch()
            base.with_suffix(".json").write_text(json.dumps({"portrait": sample, "reference": "other.png"}))
            second = Path(folder) / "nb3_20260601_121501_2_alt2.png"
            meta = Path(folder) / "nb3_20260601_121501_2.json"
            meta.write_text(json.dumps({"portrait": str(first)}))
            with patch.object(app, "image_path", str(second)):
                app.original_btn.invoke()
                pump()
                assert p.original_palette.name == Path(sample).name
                assert app.palette_panel.winfo_ismapped() and not app.role_panel.winfo_ismapped()
                assert app.live.photo and app.colours_btn.instate(["disabled"])
                copied = app.result.copy()
                app.undo()
                assert p.original_palette is None and np.array_equal(app.result, before)
                app.redo()
                assert np.array_equal(app.result, copied)
                app.original_btn.invoke()
                assert p.original_palette is None and np.array_equal(app.result, before)
                indexed = first.with_name(first.stem + "_fe.png")
                indexed.touch()
                meta.write_text(json.dumps({"portrait": str(indexed)}))
                assert nb3_tab.original_portrait_path(str(second)) == str(indexed)
                meta.write_text(json.dumps({"portrait": str(first)}))
                base.with_suffix(".json").write_text(json.dumps({"portrait": str(first)}))
                assert nb3_tab.original_portrait_path(str(second)) is None
                meta.write_text(json.dumps({"portrait": str(first) + ".missing"}))
                with patch.object(fe_app.filedialog, "askopenfilename", return_value="") as pick:
                    app.original_btn.invoke()
                    pick.assert_called_once()
                    assert p.original_palette is None
                with patch.object(fe_app.filedialog, "askopenfilename", return_value=sample):
                    app.from_png_btn.invoke()
                    assert np.array_equal(app.result, copied)
                    app.undo()
        pump()
        assert app.role_panel.winfo_ismapped() and app.colours_btn.instate(["!disabled"])
        for mode in ("Source", "Original", "Live face"):
            app.left_mode.set(mode)
            app._switch_view()
            pump()
            assert bool(app.live.winfo_ismapped()) == (mode == "Live face")

        tabs.select(2)
        pump()
        pv = app.preview_tab
        # Fit all three views on the Steam Deck's desktop without clipping.
        root.geometry("1240x720+0+0")
        pump()
        for zoom, canvas in pv._targets():
            assert canvas.winfo_width() >= zoom * fe_preview.FACE_W
            assert canvas.winfo_height() >= zoom * fe_preview.FACE_H
        assert 3 <= pv.large_zoom < 8
        pv.zoom_vars[3].set(False)
        pv.zoom_vars[1].set(False)
        pump()
        assert pv.large_zoom == 8
        pv.zoom_vars[3].set(True)
        pv.zoom_vars[1].set(True)
        pv.compare.set(True)
        pv.highlight.set(True)
        pump()
        assert pv.pair.winfo_ismapped() and pv.pair_zoom >= 3
        pv.step(1)
        state = pv.current_state()
        pv.step(-1)
        assert not pv.playing.get() and state != pv.current_state()
        pv.toggle_play()
        pv.paint_var.set("eyes")
        pv._paint_mode_changed()
        assert not pv.playing.get() and pv.play_btn.cget("text") == "Play"
        pv.toggle_play()
        assert pv.playing.get() and pv.paint_var.get() == "off"
        for kind, poses in fe_preview.PAINT_POSES.items():
            pv.paint_var.set(kind)
            pv._paint_mode_changed()
            for i, pose in enumerate(poses):
                pv.paint_scope.set(pose)
                pv._scope_changed()
                assert pv._paint_key() == f"{kind}_{i}"
                info = p.frame_info[kind]
                if not info["kept_frames"][i].any():
                    continue
                y, x = np.argwhere(info["kept_frames"][i])[0]
                tx, ty = info["tile"]
                z = pv.pair_zoom
                ev = SimpleNamespace(x=(8 * tx + x) * z, y=(8 * ty + y) * z, state=0)
                pv._press(ev, z, button=3)
                pv._release()
                pump()
                key = f"{kind}_{i}_drop"
                assert p.frame_fix[key][y, x] and not p.frame_info[kind]["kept_frames"][i, y, x]
                pv._history(app.undo)
                assert p.frame_fix[key] is None
        assert pv.open_path(str(source))
        pump()
        assert not pv.compare.get() and pv.project() is None
        pv.use_cleaner()
        pump()
        assert pv.project() is p
    finally:
        close_test_window(root)
        temp.cleanup()


def test_repeated_role_clicks():
    root = tk.Tk()
    root.attributes("-alpha", 0)
    errors = []
    try:
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(fe_app, "SETTINGS_PATH", str(Path(tmp) / "settings.json")):
            # Earlier builds saved Auto-advance on by default.
            fe_app.save_fe_settings({"auto_advance": True, "tolerance": 0.04})
            app = fe_app.FEApp(root)
            root.report_callback_exception = lambda _, err, tb: errors.append(err)
            assert not app.adv_var.get() and app.tol_var.get() == 0.04
            source, _ = make_inputs(tmp)
            with Image.open(source) as image:
                sheet = image.copy()
            # Unrelated hues make accidental replacement easy to detect.
            sheet.paste((220, 16, 16), (24, 10, 30, 16))
            sheet.paste((16, 16, 220), (46, 10, 52, 16))
            sheet.save(source)
            app.open_path(str(source))
            deadline = time.monotonic() + 15
            while not app.is_ready():
                root.update()
                assert not errors and time.monotonic() < deadline, errors
                time.sleep(0.01)
            root.update()
            view = app.res_view
            view.fit()
            root.update()

            def click(x, y, state=0):
                cx = int((x + 0.5 - view.ox) * view.zoom)
                cy = int((y + 0.5 - view.oy) * view.zoom)
                view.canvas.event_generate("<ButtonPress-1>", x=cx, y=cy, state=state)
                view.canvas.event_generate("<ButtonRelease-1>", x=cx, y=cy, state=state)
                root.update()
                assert not errors, errors

            app._role_rows["hair"]["rb"].invoke()
            click(27, 13)
            assert app.active == "hair" and app.role("hair").mask[13, 27]
            click(49, 13)
            hair = app.role("hair").mask.copy()
            assert app.active == "hair" and hair[13, 27] and hair[13, 49]
            click(27, 13, state=4)  # Ctrl removes just the red patch.
            assert not app.role("hair").mask[13, 27] and app.role("hair").mask[13, 49]
            app.undo()
            assert app.active == "hair" and np.array_equal(app.role("hair").mask, hair)
            app._role_rows["eyes"]["rb"].invoke()
            click(32, 30)
            click(48, 30)
            assert app.active == "eyes" and app.role("eyes").mask[30, [32, 48]].all()
            assert np.array_equal(app.role("hair").mask, hair)
            app.adv_var.set(True)
            click(32, 30, state=1)  # Shift still bypasses guided advance.
            assert app.active == "eyes"
            click(32, 30)
            assert app.active == "cloth_a"
            fe_app.save_fe_settings(app.collect_settings())
            assert fe_app.load_fe_settings()["guided_role_selection"]
    finally:
        close_test_window(root)


def test_prompt_modes_and_uploads():
    """Exercise the real request builder, with no network or user settings."""
    root = tk.Tk()
    root.withdraw()
    root.attributes("-alpha", 0)
    root.geometry("1366x768+0+0")
    try:
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(nb3_client, "load_api_key", return_value=("FAKE", "file")), \
             patch.object(nb3_tab, "SETTINGS_PATH", str(Path(tmp) / "settings.json")), \
             patch.object(nb3_tab, "OUT_DIR", tmp), \
             patch.object(nb3_tab.messagebox, "askyesno", side_effect=AssertionError("unexpected confirmation")), \
             patch.object(nb3_tab.messagebox, "showinfo") as notice, \
             patch.object(nb3_tab.messagebox, "showerror", side_effect=AssertionError("unexpected error")), \
             patch.object(nb3_client, "_send") as transport:
            source, ref = make_inputs(tmp)
            result_png = base64.b64encode(source.read_bytes()).decode()
            transport.return_value = {"id": "mock", "status": "completed", "steps": [
                {"type": "model_output", "content": [{"type": "image", "mime_type": "image/png",
                                                        "data": result_png}]}]}
            pm = nb3_tab.PortraitMakerTab(root, root)
            pm.pack(fill="both", expand=True)
            root.deiconify()
            root.update()
            pm.set_input("portrait", str(source))
            pm.set_input("reference", str(ref))
            pm.rdesc_var.set("reference-only detail")
            assert pm.portrait.image.size == (128, 128)
            pm.prompt_tabs.select(1)
            root.update()
            assert not pm.reference.winfo_ismapped()
            pm.generate()
            assert notice.called and not pm.busy and not transport.called
            text = "Give the character blue hair.\nKeep the original expression."
            pm.custom_txt.insert("1.0", text)
            assert text in pm.final_prompt() and "reference-only detail" not in pm.final_prompt()
            pm.guidance_var.set(False)
            pm.upload_var.set("1024 px wide")
            pm.size_var.set("2K")
            assert pm.final_prompt() == text
            pm.save_settings()
            saved = nb3_tab.load_settings()
            assert saved["prompt_mode"] == "description" and saved["custom_prompt"] == text
            assert saved["upload_size"] == "1024 px wide" and not saved["sheet_guidance"]
            assert saved["reference_path"] == str(ref)
            with patch.object(pm.worker, "submit") as submit:
                pm.generate()
                job = submit.call_args.args[0]
                pm.prompt_tabs.select(0)
                pm.upload_var.set("128 px wide")
                root.update()
                path, _ = job()
                pm._set_busy(False)
                body = json.loads(transport.call_args.args[0].data)
                assert body["response_format"]["image_size"] == "2K"
                assert [part["type"] for part in body["input"]] == ["text", "image", "text"]
                assert body["input"][-1]["text"] == text
                with Image.open(io.BytesIO(base64.b64decode(body["input"][1]["data"]))) as sent:
                    expected = np.asarray(pm.portrait.image).repeat(8, 0).repeat(8, 1)
                    assert sent.size == (1024, 1024) and np.array_equal(np.asarray(sent), expected)
                meta = nb3_tab.read_meta(path)
                assert meta["upload_dimensions"] == [1024, 1024] and not meta["reference"]
                assert "reference-only detail" not in json.dumps(meta)
                assert pm.reference.winfo_ismapped() and pm.reference.path == str(ref)
                pm.generate()
                submit.call_args.args[0]()
                pm._set_busy(False)
                parts = json.loads(transport.call_args.args[0].data)["input"]
                assert len(parts) == 5 and "reference-only detail" in parts[-1]["text"]
                assert base64.b64decode(parts[3]["data"]) == ref.read_bytes()
                with Image.open(io.BytesIO(base64.b64decode(parts[1]["data"]))) as sent:
                    assert sent.size == (128, 128)
                pm.prompt_tabs.select(1)
                pm.show_result(path)
                pm.use_result_as_portrait()
                assert pm.portrait.path == path and pm.final_prompt() == text
    finally:
        close_test_window(root)


def test_custom_engine_and_source_warnings():
    root = tk.Tk()
    root.withdraw()
    root.attributes("-alpha", 0)
    errors = []
    try:
        with tempfile.TemporaryDirectory() as tmp, patch.object(nb3_client, "load_api_key", return_value=("", "")), \
                patch.object(nb3_tab, "load_settings", return_value=dict(nb3_tab.DEFAULTS)), \
                patch.object(fe_app, "load_fe_settings", return_value=dict(fe_app.DEFAULT_SETTINGS)):
            app, pm, tabs = fe_app.build_main_window(root)
            root.report_callback_exception = lambda _, err, tb: errors.append(err)
            tabs.select(0)
            root.deiconify()
            root.update()
            src = np.full((112, 128, 3), (168, 208, 160), np.uint8)
            for i in range(31):
                src[10:50, 10+i:11+i] = (i*7, i*3, 128)
            path = str(Path(tmp) / "source.png")
            Image.fromarray(src).save(path)
            # Full-body art is unrestricted, even when it has more than 16,384 colours.
            ref = Path(tmp) / "reference.png"
            gradient = np.zeros((256, 256, 3), np.uint8)
            gradient[:, :, 0], gradient[:, :, 1] = np.indices((256, 256))
            Image.fromarray(gradient).save(ref)
            with patch.object(Image.Image, "getcolors", side_effect=AssertionError("counted reference colours")):
                pm.set_input("reference", str(ref))
            root.update()
            assert pm.reference.image.size == (256, 256)
            assert not hasattr(pm.reference, "palette_warning")
            assert not pm.portrait.palette_warning.winfo_manager()
            pm.set_input("portrait", path)
            root.update()
            assert pm.portrait.palette_warning.winfo_ismapped()
            assert "32 colours" in pm.portrait.palette_warning.cget("text")
            # The toggle stays with the upload settings, above the warning,
            # even when the narrower reference layout needs a second row.
            toggle = pm.custom_cb
            controls = toggle.master
            assert controls.master is pm.portrait
            root.geometry("1100x720+0+0")
            for mode in (0, 1, 0):
                pm.prompt_tabs.select(mode)
                root.update()
                assert toggle.winfo_ismapped()
                assert toggle.winfo_x() + toggle.winfo_reqwidth() <= controls.winfo_width()
                assert controls.winfo_y() + controls.winfo_height() <= pm.portrait.palette_warning.winfo_y()
                if mode == 1:
                    assert toggle.grid_info()["column"] == 1
            pm.set_input("reference", "")
            assert pm.portrait.palette_warning.winfo_ismapped()
            assert "16 colors" in pm.final_prompt()
            pm.custom_cb.invoke()
            assert app.custom_var.get() and "16 colors" not in pm.final_prompt()
            assert "Choose Custom Engine" not in pm.portrait.palette_warning.cget("text")
            pm.set_input("portrait", "")
            assert not pm.portrait.palette_warning.winfo_manager()
            pm.prompt_tabs.select(1)
            pm.custom_txt.insert("1.0", "Change the expression.")
            assert "16 colors" not in pm.final_prompt()
            pm.guidance_var.set(False)
            assert pm.final_prompt() == "Change the expression."
            pm.custom_cb.invoke()
            tabs.select(1)
            app.open_path(path)
            deadline = time.monotonic() + 15
            while not app.is_ready():
                root.update()
                assert not errors and time.monotonic() < deadline
                time.sleep(0.01)
            root.update()
            assert app.source_warning.winfo_ismapped()
            app.custom_cb.invoke()
            root.update()
            assert app.collect_settings()["custom_engine"] and pm.custom_var.get()
            assert len(app.project.palette()) == 32 and app.palette_nav.winfo_ismapped()
            app.palette_next.invoke()
            assert "21" in app.palette_range.cget("text")
            app.custom_cb.invoke()
            assert len(app.project.palette()) == 16 and "32" in app.palette_note.cget("text")
            app.undo()
            assert pm.custom_var.get() and len(app.project.palette()) == 32
            app.redo()
            assert not pm.custom_var.get() and len(app.project.palette()) == 16
            big = np.repeat(np.repeat(src, 2, axis=0), 2, axis=1)
            Image.fromarray(big).save(path)
            assert len(app._automatic_palette(path, np.asarray(Image.fromarray(big).convert("RGBA"))).full_colors) == 32
            # Exactly 16 visible colours must not trigger the warning.
            src[:, 25:] = src[0, 0]
            Image.fromarray(src).save(path)
            pm.set_input("portrait", path)
            assert not pm.portrait.palette_warning.winfo_manager()
            assert not errors, errors
    finally:
        close_test_window(root)


def test_prompt_keyboard_and_tab_focus():
    root = tk.Tk()
    root.withdraw()
    root.attributes("-alpha", 0)
    errors = []

    def press(sequence):
        root.focus_get().event_generate(f"<{sequence}>")
        root.update()
        assert not errors, errors

    try:
        settings = dict(nb3_tab.DEFAULTS, changes="saved changes", portrait_desc="original",
                        template=nb3_tab.DEFAULT_TEMPLATE.replace("{palette}", nb3_tab.GBA_PALETTE_LINE),
                        custom_prompt="first line\nsecond line")
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(nb3_client, "load_api_key", return_value=("", "")), \
                patch.object(nb3_tab, "load_settings", return_value=settings), \
                patch.object(nb3_tab, "OUT_DIR", tmp), \
                patch.object(fe_app, "load_fe_settings", return_value=dict(fe_app.DEFAULT_SETTINGS)), \
                patch.object(nb3_tab.PortraitMakerTab, "generate") as generate:
            app, pm, tabs = fe_app.build_main_window(root)
            root.report_callback_exception = lambda _, err, tb: errors.append(err)
            root.deiconify()
            tabs.select(0)
            root.update()
            pm.pdesc_entry.focus_force()
            root.update()
            # Route Tk's clipboard commands to this test interpreter only.
            # Exercise the real key bindings without touching the OS clipboard.
            root.tk.eval("""
                rename ::clipboard ::originalClipboard
                proc ::clipboard {action args} {
                    if {$action eq "clear"} {set ::testClip ""}
                    if {$action eq "append"} {append ::testClip [lindex $args end]}
                    return $::testClip
                }
                rename ::tk::GetSelection ::tk::originalGetSelection
                proc ::tk::GetSelection {w selection} {return $::testClip}
            """)
            press("Control-a")
            press("Control-x")
            assert pm.pdesc_var.get() == "" and root.tk.eval("set ::testClip") == "original"
            press("Control-v")
            assert pm.pdesc_var.get() == "original"
            press("Control-a")
            press("b")
            assert pm.pdesc_var.get() == "b"
            press("Control-z")
            assert pm.pdesc_var.get() == "original"
            press("Control-y")
            assert pm.pdesc_var.get() == "b"
            press("Tab")
            assert root.focus_get() is pm.rdesc_entry
            press("Tab")
            assert root.focus_get() is pm.changes_txt
            press("Tab")
            assert root.focus_get() is pm.tmpl_txt
            press("Control-z")
            assert pm.template() == nb3_tab.DEFAULT_TEMPLATE
            press("Control-a")
            press("x")
            pm.custom_cb.invoke()
            press("Control-z")
            assert pm.template() == nb3_tab.DEFAULT_TEMPLATE
            assert pm.final_prompt().endswith(nb3_tab.CUSTOM_PALETTE_LINE)
            pm.custom_cb.invoke()
            assert pm.final_prompt().endswith(nb3_tab.GBA_PALETTE_LINE)
            press("Shift-Tab")
            assert root.focus_get() is pm.changes_txt and pm.changes() == "saved changes"
            pm.prompt_tabs.select(1)
            root.update()
            assert root.focus_get() is pm.custom_txt
            press("Control-a")
            assert pm.custom_txt.get("sel.first", "sel.last") == settings["custom_prompt"]
            press("Control-c")
            assert root.tk.eval("set ::testClip") == settings["custom_prompt"]
            press("x")
            press("Control-z")
            assert pm.custom_txt.get("1.0", "end-1c") == settings["custom_prompt"]
            press("Control-Shift-Z")
            assert pm.custom_txt.get("1.0", "end-1c") == "x"
            with patch.object(tk.Menu, "tk_popup") as popup:
                press("Shift-F10")
                popup.assert_called_once()
            menu = next(w for w in pm.custom_txt.winfo_children() if isinstance(w, tk.Menu))
            menu.invoke("Select All")
            assert pm.custom_txt.get("sel.first", "sel.last") == "x"
            menu.invoke("Paste")
            assert pm.custom_txt.get("1.0", "end-1c") == settings["custom_prompt"]
            press("Control-z")
            press("Control-Return")
            generate.assert_called_once()
            assert pm.custom_txt.get("1.0", "end-1c") == "x"
            pm.preview_prompt()
            root.update()
            preview = root.focus_get()
            assert preview.winfo_toplevel() != root
            press("Control-a")
            assert preview.get("sel.first", "sel.last") == pm.final_prompt()
            press("Control-Return")
            press("Escape")
            pm.prompt_tabs.select(0)
            root.update()
            assert root.focus_get() is pm.changes_txt
            tabs.select(2)
            root.update()
            pv = app.preview_tab
            assert root.focus_get() is pv.view
            press("Control-Return")
            generate.assert_called_once()
            press("space")
            assert not pv.playing.get()
            press("Right")
            state = pv.current_state()
            press("Left")
            assert pv.current_state() != state
            with patch.object(pv, "_history") as history:
                press("Control-z")
                history.assert_called_with(app.undo)
                press("Control-Shift-Z")
                history.assert_called_with(app.redo)
            tabs.select(1)
            root.update()
            grid = app.grid_var.get()
            press("Control-g")
            assert app.grid_var.get() == grid
            press("g")
            assert app.grid_var.get() != grid
            assert pm.changes() == "saved changes"
    finally:
        close_test_window(root)


def test_history_save_and_alternates():
    root = tk.Tk()
    root.withdraw()
    try:
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(nb3_client, "load_api_key", return_value=("", "")), \
                patch.object(nb3_tab, "load_settings", return_value=dict(nb3_tab.DEFAULTS)), \
                patch.object(nb3_tab, "OUT_DIR", tmp):
            main = Path(tmp) / "nb3_20261211_123456.png"
            alt = main.with_name(main.stem + "_alt2.png")
            Image.new("RGB", (8, 8), "red").save(main)
            data = main.read_bytes()
            alt.write_bytes(data)
            main.with_suffix(".json").write_text(json.dumps({"prompt": "Test prompt"}))
            pm = nb3_tab.PortraitMakerTab(root, root)
            assert pm.show_result(str(main))
            with patch.object(nb3_tab.filedialog, "asksaveasfilename", return_value=str(main)):
                pm.save_result_dialog()
                assert main.read_bytes() == data
            copy = Path(tmp) / "copy.png"
            with patch.object(nb3_tab.filedialog, "asksaveasfilename", return_value=str(copy)):
                pm.save_result_dialog()
                assert copy.read_bytes() == data
            with patch.object(nb3_tab.messagebox, "askyesno", return_value=False) as confirm:
                pm.delete_result()
                assert "alternate" in confirm.call_args.args[1] and alt.exists()
            assert pm.show_result(str(alt))
            with patch.object(pm, "_prompt_window") as viewer:
                pm.show_result_prompt()
                assert viewer.call_args.args[1] == "Test prompt"
            pm._hist = [str(Path(tmp) / "missing.png")]
            with patch.object(pm.hist_menu, "tk_popup") as popup:
                pm._hist_menu(SimpleNamespace(y=2, x_root=0, y_root=0))
                popup.assert_not_called()
    finally:
        close_test_window(root)


def test_help_window():
    root = tk.Tk()
    root.withdraw()
    root.attributes("-alpha", 0)
    try:
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(nb3_tab, "OUT_DIR", tmp), \
             patch.object(nb3_client, "load_api_key", return_value=("", "")), \
             patch.object(nb3_tab, "load_settings", return_value=dict(nb3_tab.DEFAULTS)), \
             patch.object(fe_app, "load_fe_settings", return_value=dict(fe_app.DEFAULT_SETTINGS)):
            app, maker, tabs = fe_app.build_main_window(root)
            root.deiconify()
            root.update()
            maker.show_help()
            guide = root.children["guide"]
            guide.attributes("-alpha", 0)
            root.update()
            assert guide.topic.get() == "Portrait Maker"
            assert nb3_client.key_path() not in guide.text.get("1.0", "end")
            assert guide.grab_current() is None
            app.show_help()
            assert guide.topic.get() == "Sprite Cleaner" and root.children["guide"] is guide
            assert guide.text.cget("state") == "disabled"
            guide.geometry("530x360")
            root.update()
            assert guide.text.yview()[1] < 1
            guide.text.yview_moveto(1)
            tabs.select(2)
            root.update()
            root.focus_force()
            root.event_generate("<F1>")
            root.update()
            assert guide.topic.get() == "Preview" and guide.text.yview()[0] == 0
            guide.text.event_generate("<<SelectAll>>")
            assert guide.text.tag_ranges("sel")
            guide.text.focus_force()
            guide.text.event_generate("<Escape>")
            root.update()
            assert "guide" not in root.children
    finally:
        close_test_window(root)


if __name__ == "__main__":
    test_cleaner_to_preview()
    test_repeated_role_clicks()
    test_prompt_modes_and_uploads()
    test_custom_engine_and_source_warnings()
    test_prompt_keyboard_and_tab_focus()
    test_history_save_and_alternates()
    test_help_window()
    print("7/7 passed")
