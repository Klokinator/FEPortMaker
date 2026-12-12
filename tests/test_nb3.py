"""Plain-assert tests for nb3_client.py / nb3_tab.py helpers (no network, no API key).

Run:  .venv/Scripts/python.exe tests/test_nb3.py
"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
import traceback
import urllib.error

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import nb3_client as C  # noqa: E402


def _png(color=(255, 0, 0), size=(8, 8)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


def _jpeg() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (8, 8), (0, 0, 255)).save(b, "JPEG")
    return b.getvalue()


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


class _Resp:
    def __init__(self, body: bytes):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    """Stands in for urllib's opener: records requests, returns canned responses."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def open(self, req, timeout=None):
        self.requests.append((req, timeout))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return _Resp(json.dumps(r).encode() if isinstance(r, dict) else r)


def _http_error(code: int, body: dict):
    return urllib.error.HTTPError("https://x", code, "err", {}, io.BytesIO(json.dumps(body).encode()))


def test_build_request_asks_for_png():
    body = C.build_request("do it", [("GBA Portrait", b"abc", "image/png"), ("Ref", b"def", "image/jpeg")],
                           aspect_ratio="1:1", image_size="2K", thinking_level="high")
    assert body["model"] == C.MODEL == "gemini-nano-banana-3"
    rf = body["response_format"]
    assert rf == {"type": "image", "mime_type": "image/png", "aspect_ratio": "1:1", "image_size": "2K"}
    parts = body["input"]
    assert [p["type"] for p in parts] == ["text", "image", "text", "image", "text"]
    assert parts[0]["text"] == "GBA Portrait:" and parts[1]["mime_type"] == "image/png"
    assert base64.b64decode(parts[3]["data"]) == b"def" and parts[-1]["text"] == "do it"
    assert body["generation_config"] == {"thinking_level": "high"}
    # 'match input' aspect / default thinking are omitted
    b2 = C.build_request("x", [], aspect_ratio=None, thinking_level=None)
    assert "aspect_ratio" not in b2["response_format"] and "generation_config" not in b2
    assert b2["response_format"]["mime_type"] == "image/png"


def test_extract_documented_steps_shape_skips_thoughts():
    want = _png((1, 2, 3))
    resp = {"id": "abc", "status": "completed", "steps": [
        {"type": "thought", "content": [{"type": "image", "mime_type": "image/png", "data": _b64(_png((9, 9, 9)))}]},
        {"type": "model_output", "content": [{"type": "text", "text": "Here you go"},
                                              {"type": "image", "mime_type": "image/png", "data": _b64(want)}]}]}
    imgs = C.extract_images(resp)
    assert len(imgs) == 1 and imgs[0][0] == want and imgs[0][1] == "image/png"
    assert C.extract_text(resp) == "Here you go"


def test_extract_fallback_shapes():
    want = _png((4, 5, 6))
    for resp in ({"output_image": {"data": _b64(want), "mime_type": "image/png"}},
                 {"outputs": [{"type": "image", "data": _b64(want), "mime_type": "image/png"}]},
                 {"candidates": [{"content": {"parts": [{"text": "hi"},
                                                         {"inlineData": {"mimeType": "image/png",
                                                                         "data": _b64(want)}}]}}]}):
        imgs = C.extract_images(resp)
        assert imgs and imgs[0][0] == want, resp.keys()


def test_generate_converts_jpeg_to_png():
    op = FakeOpener({"id": "i1", "status": "completed", "steps": [
        {"type": "model_output", "content": [{"type": "image", "mime_type": "image/jpeg", "data": _b64(_jpeg())}]}]})
    res = C.generate("KEY", "p", [("GBA Portrait", _png(), "image/png")], opener=op, timeout=5)
    assert res.png[:8] == C.PNG_MAGIC and res.source_mime == "image/jpeg"
    req, timeout = op.requests[0]
    assert req.full_url.endswith("/v1beta/interactions") and req.get_method() == "POST"
    hdrs = {k.lower(): v for k, v in req.header_items()}
    assert hdrs["x-goog-api-key"] == "KEY" and hdrs["api-revision"] == C.API_REVISION
    sent = json.loads(req.data)
    assert sent["response_format"]["mime_type"] == "image/png"


def test_generate_polls_when_not_finished():
    done = {"id": "i2", "status": "completed", "steps": [
        {"type": "model_output", "content": [{"type": "image", "mime_type": "image/png", "data": _b64(_png())}]}]}
    op = FakeOpener({"id": "i2", "status": "in_progress"}, done)
    old = C.time.sleep
    C.time.sleep = lambda s: None
    try:
        res = C.generate("KEY", "p", [], opener=op, timeout=60)
    finally:
        C.time.sleep = old
    assert res.png[:8] == C.PNG_MAGIC and len(op.requests) == 2
    assert op.requests[1][0].get_method() == "GET" and op.requests[1][0].full_url.endswith("/interactions/i2")


def test_refusal_and_errors():
    op = FakeOpener({"id": "x", "status": "completed", "steps": [
        {"type": "model_output", "content": [{"type": "text", "text": "I can't help with that."}]}]})
    try:
        C.generate("KEY", "p", [], opener=op)
        raise AssertionError("expected NB3Error")
    except C.NB3Error as e:
        assert e.kind == "refused" and "can't help" in str(e)
    cases = [(_http_error(400, {"error": {"code": 400, "message": "API key not valid.", "status": "INVALID_ARGUMENT"}}),
              "auth"),
             (_http_error(429, {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}}),
              "quota"),
             (_http_error(500, {"error": {"code": 500, "message": "boom"}}), "server"),
             (urllib.error.URLError("no route"), "network")]
    for exc, kind in cases:
        try:
            C.generate("KEY", "p", [], opener=FakeOpener(exc))
            raise AssertionError("expected NB3Error")
        except C.NB3Error as e:
            assert e.kind == kind, (e.kind, kind, str(e))
            assert "KEY" not in str(e)        # never echo the key
    try:
        C.generate("", "p", [])
        raise AssertionError("expected NB3Error")
    except C.NB3Error as e:
        assert e.kind == "auth"


def test_key_storage_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        old_dir = C.key_dir
        old_env = {k: os.environ.pop(k, None) for k in C.KEY_ENV_VARS}
        C.key_dir = lambda: d
        try:
            assert C.load_api_key() == ("", "")
            os.environ["GEMINI_API_KEY"] = "envkey"
            assert C.load_api_key() == ("envkey", "env:GEMINI_API_KEY")
            C.save_api_key("  filekey123456 \n")
            assert C.load_api_key() == ("filekey123456", "file")
            assert os.path.dirname(C.key_path()) == d
            assert C.mask_key("filekey123456") == "…3456"
            C.forget_api_key()
            assert C.load_api_key()[1] == "env:GEMINI_API_KEY"
        finally:
            C.key_dir = old_dir
            os.environ.pop("GEMINI_API_KEY", None)
            for k, v in old_env.items():
                if v is not None:
                    os.environ[k] = v
    # the real location is outside the tool folder
    assert not os.path.abspath(C.key_path()).startswith(ROOT)


def test_encode_image_file():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "a.png")
        open(p, "wb").write(_png())
        data, mime = C.encode_image_file(p)
        assert mime == "image/png" and data == open(p, "rb").read()
        g = os.path.join(d, "a.gif")
        Image.new("P", (4, 4)).save(g)
        data, mime = C.encode_image_file(g)
        assert mime == "image/png" and data[:8] == C.PNG_MAGIC


def test_compose_prompt_and_save_result():
    import nb3_tab as T
    p = T.compose_prompt(T.DEFAULT_TEMPLATE, "blonde girl", "red-haired knight", "")
    assert "blonde girl (GBA Portrait)" in p and "red-haired knight (Fullbody Reference)" in p
    assert "{" not in p and "\n\n\n" not in p
    p2 = T.compose_prompt(T.DEFAULT_TEMPLATE, "a", "b", "Make the ties blue.")
    assert "\n\nMake the ties blue.\n\n" in p2
    assert p2.endswith("Keep the color count for the final image at 16 colors.")
    with tempfile.TemporaryDirectory() as d:
        res = C.NB3Result(png=_png(), source_mime="image/png", extra_images=[_png((0, 255, 0))], elapsed=12.3)
        path, _ = T.save_result(res, {"prompt": p2}, out_dir=d)
        path2, _ = T.save_result(res, {"prompt": p2}, out_dir=d)
        assert path != path2 and os.path.isfile(path) and os.path.isfile(path2)
        meta = T.read_meta(path)
        assert meta["prompt"] == p2 and meta["elapsed"] == 12.3
        assert any(f.endswith("_alt2.png") for f in os.listdir(d))


def test_parse_drop():
    import tkinter as tk
    import fe_dnd
    with tempfile.TemporaryDirectory() as d:
        a = os.path.join(d, "with space.png")
        b = os.path.join(d, "b.txt")
        for f in (a, b):
            open(f, "wb").write(b"x")
        r = tk.Tcl()
        got = fe_dnd.parse_drop(r, "{%s} %s %s" % (a.replace("\\", "/"), b.replace("\\", "/"), "C:/nope.png"))
        assert [os.path.normcase(x) for x in got] == [os.path.normcase(os.path.normpath(a)),
                                                      os.path.normcase(os.path.normpath(b))]
        assert fe_dnd.image_paths(got) == [got[0]]
        from pathlib import Path
        assert fe_dnd.parse_drop(r, Path(a).as_uri()) == [os.path.normpath(a)]


def test_review_regressions():
    import http.client
    red = _png((255, 0, 0))
    # echoed input / thinking drafts are never taken as the output
    resp = {"steps": [{"type": "user_input", "content": [{"type": "image", "mime_type": "image/png", "data": _b64(red)}]},
                      {"type": "thinking", "content": [{"type": "image", "mime_type": "image/png", "data": _b64(red)}]},
                      {"type": "model_output", "content": [{"type": "text", "text": "I can't help with that"}]}]}
    assert C.extract_images(resp) == []
    try:
        C.generate("KEY", "p", [], opener=FakeOpener(resp))
        raise AssertionError("expected NB3Error")
    except C.NB3Error as e:
        assert e.kind == "refused"
    # empty output_text does not hide step text
    assert C.extract_text({"output_text": "", "steps": [{"type": "model_output",
                                                         "content": [{"type": "text", "text": "hi"}]}]}) == "hi"
    # dropped connections become network errors
    for exc in (http.client.RemoteDisconnected("gone"), ConnectionResetError(10054, "reset")):
        try:
            C.generate("KEY", "p", [], opener=FakeOpener(exc))
            raise AssertionError("expected NB3Error")
        except C.NB3Error as e:
            assert e.kind == "network"
    # a bad extra image does not lose the good one
    resp = {"steps": [{"type": "model_output", "content": [
        {"type": "image", "mime_type": "image/png", "data": _b64(red)},
        {"type": "image", "mime_type": "image/png", "data": _b64(b"notanimage" * 5)}]}]}
    res = C.generate("KEY", "p", [], opener=FakeOpener(resp))
    assert res.png == red and res.extra_images == []
    with tempfile.TemporaryDirectory() as d:
        # big dimensions are shrunk even when the file is small
        big = os.path.join(d, "big.png")
        Image.new("P", (6000, 4000)).save(big)
        data, mime = C.encode_image_file(big)
        with Image.open(io.BytesIO(data)) as im:
            assert max(im.size) <= C.MAX_INPUT_SIDE
        # 16-bit input is rescaled, not clipped to white
        t16 = os.path.join(d, "g16.tif")
        Image.new("I;16", (4, 4), 32768).save(t16)
        data, mime = C.encode_image_file(t16)
        with Image.open(io.BytesIO(data)) as im:
            assert 100 < im.convert("L").getpixel((0, 0)) < 160
        bad = os.path.join(d, "bad.png")
        open(bad, "wb").write(b"\x89PNG\r\n\x1a\nbroken")
        try:
            C.encode_image_file(bad)
            raise AssertionError("expected NB3Error")
        except C.NB3Error as e:
            assert e.kind == "bad_request"


def test_pad_short_portrait():
    import nb3_tab as T
    img = Image.new("RGBA", (128, 112), (161, 199, 150, 255))
    img.putpixel((50, 111), (1, 2, 3, 255))
    assert T.is_short_portrait((128, 112)) and T.is_short_portrait((256, 224))
    assert not T.is_short_portrait((128, 128)) and not T.is_short_portrait((1024, 1024))
    out = T.pad_short_portrait(img)
    assert out.size == (128, 128)
    assert out.getpixel((50, 111)) == (1, 2, 3, 255)                       # original kept
    assert all(out.getpixel((x, y)) == (161, 199, 150, 255) for x in (0, 64, 127) for y in (112, 127))
    sq = Image.new("RGBA", (1024, 1024))
    assert T.pad_short_portrait(sq) is sq                                  # other sizes untouched
    assert T.png_bytes(out)[:8] == C.PNG_MAGIC


def test_upload_scale_preserves_exact_pixels():
    import nb3_tab as T
    import numpy as np
    # Include transparency and an uncommon colour on the last row.
    img = Image.new("RGBA", (128, 112), (161, 199, 150, 0))
    img.putpixel((50, 111), (1, 2, 3, 255))
    img.putpixel((27, 5), (82, 35, 96, 123))
    original, padded = T.prepare_portrait(img, True, "Original size")
    assert original.size == (128, 128) and padded
    large, padded = T.prepare_portrait(img, True, "1024 px wide")
    assert large.size == (1024, 1024) and padded
    assert np.array_equal(np.asarray(large), np.asarray(original).repeat(8, 0).repeat(8, 1))
    reduced, padded = T.prepare_portrait(large, True, "128 px wide")
    assert not padded and reduced.tobytes() == original.tobytes()
    unpadded, padded = T.prepare_portrait(img, False, "1024 px wide")
    assert not padded and unpadded.size == (1024, 896)
    assert T.prepare_portrait(img, False, "Original size")[0] is img
    assert T.prepare_portrait(large, True, "Original size")[0] is large


def main() -> int:
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"ok   {name}")
        except Exception:
            failed += 1
            print(f"FAIL {name}")
            traceback.print_exc()
    print(f"{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
