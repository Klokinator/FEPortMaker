"""Minimal Nano Banana 3 (gemini-nano-banana-3) client for the Gemini Developer API.

Uses only the standard library (urllib) so it works on Python 3.10, where the
official google-genai SDK (3.11+) cannot be installed.  It calls the
Interactions endpoint and asks for a PNG explicitly (``response_format``
``mime_type: image/png``); the API would otherwise return JPEG for opaque
images.  Should anything other than PNG come back anyway, the bytes are
converted to PNG locally with Pillow, so callers always get PNG bytes.

Docs: https://aistudio.google.com/docs/image-generation
"""
from __future__ import annotations

import base64
import http.client
import io
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

API_BASE = "https://generativelanguage.googleapis.com/v1beta"
MODEL = "gemini-nano-banana-3"
API_REVISION = "2026-05-20"
DEFAULT_TIMEOUT = 360.0            # docs: use >= 300 s for 4K/8K output and high thinking
ASPECT_RATIOS = ["1:1", "1:4", "1:8", "2:3", "3:2", "3:4", "4:1", "4:3", "4:5", "5:4", "8:1",
                 "9:16", "16:9", "21:9"]
IMAGE_SIZES = ["1K", "2K", "4K"]   # 8K exists but is pointless (and slow/expensive) for 128x112 sprites
THINKING_LEVELS = ["minimal", "medium", "high"]
MAX_INPUT_BYTES = 7 * 1024 * 1024  # re-encode / shrink bigger inputs (inline request size limit)
MAX_INPUT_SIDE = 3072

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
KEY_ENV_VARS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")


class NB3Error(Exception):
    """API / network failure with a user-facing message.

    kind: auth | quota | bad_request | refused | no_image | server | network | timeout
    """

    def __init__(self, message: str, kind: str = "server", status: int | None = None, detail: str = ""):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.detail = detail


@dataclass
class NB3Result:
    png: bytes                        # always PNG
    source_mime: str                  # what the API actually sent (image/png expected)
    text: str = ""                    # any text the model returned alongside the image
    interaction_id: str = ""
    extra_images: list = field(default_factory=list)   # further PNGs if the model sent several
    elapsed: float = 0.0


# --------------------------------------------------------------------------
# API key storage (outside the project folder; never logged)
# --------------------------------------------------------------------------
def key_dir() -> str:
    if sys.platform == "linux":
        from fe_paths import CONFIG_DIR
        return CONFIG_DIR
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "FE Portrait Maker")
    return os.path.join(os.path.expanduser("~"), ".config", "fe-portrait-maker")


def key_path() -> str:
    return os.path.join(key_dir(), "gemini_api_key.txt")


def load_api_key() -> tuple[str, str]:
    """(key, source) - source is 'file', 'env:NAME' or '' when there is none."""
    try:
        with open(key_path(), "r", encoding="utf-8") as f:
            k = f.read().strip()
        if k:
            return k, "file"
    except OSError:
        pass
    for name in KEY_ENV_VARS:
        k = (os.environ.get(name) or "").strip()
        if k:
            return k, f"env:{name}"
    return "", ""


def save_api_key(key: str) -> str:
    key = (key or "").strip()
    os.makedirs(key_dir(), exist_ok=True)
    p = key_path()
    with open(p, "w", encoding="utf-8") as f:
        f.write(key)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


def forget_api_key() -> None:
    try:
        os.remove(key_path())
    except OSError:
        pass


def mask_key(key: str) -> str:
    key = key or ""
    return "(none)" if not key else ("…" + key[-4:] if len(key) > 8 else "set")


# --------------------------------------------------------------------------
# images
# --------------------------------------------------------------------------
def sniff_mime(data: bytes) -> str:
    if data[:8] == PNG_MAGIC:
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "application/octet-stream"


def to_png(data: bytes) -> bytes:
    """Any image bytes -> PNG bytes (no-op for PNG)."""
    if data[:8] == PNG_MAGIC:
        return data
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        im.load()
        if im.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        out = io.BytesIO()
        im.save(out, format="PNG")
        return out.getvalue()


def encode_image_file(path: str) -> tuple[bytes, str]:
    """Read an image for upload -> (bytes, mime).  PNG/JPEG/WebP are sent as-is unless
    very large; anything else (GIF, BMP, ...) or oversize images are re-encoded as PNG."""
    from PIL import Image, UnidentifiedImageError
    with open(path, "rb") as f:
        data = f.read()
    mime = sniff_mime(data)
    try:
        with Image.open(io.BytesIO(data)) as im:
            size = im.size
            if (mime in ("image/png", "image/jpeg", "image/webp") and len(data) <= MAX_INPUT_BYTES
                    and max(size) <= MAX_INPUT_SIDE):
                return data, mime
            im.load()
            im = _to_8bit(im)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as e:
        raise NB3Error(f"Could not read input image {os.path.basename(path)}: {e}", "bad_request") from None
    side = min(MAX_INPUT_SIDE, max(im.size))
    while True:
        cur = im
        if max(im.size) > side:
            s = side / max(im.size)
            cur = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
        out = io.BytesIO()
        cur.save(out, format="PNG", optimize=True)
        if out.tell() <= MAX_INPUT_BYTES:
            return out.getvalue(), "image/png"
        if cur.mode == "RGB":                       # photographic, no alpha: JPEG is far smaller
            out = io.BytesIO()
            cur.save(out, format="JPEG", quality=92)
            if out.tell() <= MAX_INPUT_BYTES:
                return out.getvalue(), "image/jpeg"
        if side <= 256:
            raise NB3Error(f"Input image {os.path.basename(path)} is too large to send.", "bad_request")
        side = int(side * 0.75)


def _to_8bit(im):
    """Any Pillow image -> 8-bit RGB / RGBA (16-bit and float modes are rescaled, not clipped)."""
    from PIL import Image
    if im.mode in ("I", "I;16", "I;16B", "I;16L", "I;16N", "F"):
        arr = __import__("numpy").asarray(im, dtype="float64")
        lo, hi = float(arr.min()), float(arr.max())
        if im.mode.startswith("I;16"):
            lo, hi = 0.0, 65535.0
        scaled = (arr - lo) / (hi - lo) * 255.0 if hi > lo else arr * 0
        im = Image.fromarray(scaled.clip(0, 255).astype("uint8"), "L")
    alpha = "A" in im.getbands() or (im.mode == "P" and "transparency" in im.info)
    return im.convert("RGBA" if alpha else "RGB")


# --------------------------------------------------------------------------
# request / response
# --------------------------------------------------------------------------
def build_request(prompt: str, images: list, *, aspect_ratio: str | None = "1:1",
                  image_size: str = "1K", thinking_level: str | None = None,
                  model: str = MODEL) -> dict:
    """images: list of (label, bytes, mime).  Each image is preceded by a short text part
    with its label (e.g. 'GBA Portrait:') so the prompt can refer to it by name."""
    parts: list[dict] = []
    for label, data, mime in images:
        if label:
            parts.append({"type": "text", "text": f"{label}:"})
        parts.append({"type": "image", "mime_type": mime, "data": base64.b64encode(data).decode("ascii")})
    parts.append({"type": "text", "text": prompt})
    rf: dict = {"type": "image", "mime_type": "image/png"}
    if aspect_ratio:
        rf["aspect_ratio"] = aspect_ratio
    if image_size:
        rf["image_size"] = image_size
    body: dict = {"model": model, "input": parts, "response_format": rf}
    if thinking_level:
        body["generation_config"] = {"thinking_level": thinking_level}
    return body


def _b64(s) -> bytes | None:
    if not isinstance(s, str) or len(s) < 16:
        return None
    try:
        return base64.b64decode(s + "=" * (-len(s) % 4), validate=False)
    except Exception:
        return None


def _is_image_block(d: dict) -> bool:
    t = str(d.get("type", "")).lower()
    mime = str(d.get("mime_type") or d.get("mimeType") or "").lower()
    return isinstance(d.get("data"), str) and (t == "image" or mime.startswith("image/"))


def _walk_images(node, out: list, skip_thoughts: bool = True) -> None:
    """Collect (bytes, mime) from any image-looking object, depth first, in order."""
    if isinstance(node, dict):
        t = str(node.get("type", "")).lower()
        if skip_thoughts and (t == "thought" or node.get("thought") is True):
            return
        if _is_image_block(node):
            b = _b64(node["data"])
            if b:
                out.append((b, str(node.get("mime_type") or node.get("mimeType") or sniff_mime(b))))
            return
        inline = node.get("inlineData") or node.get("inline_data")
        if isinstance(inline, dict) and isinstance(inline.get("data"), str):
            b = _b64(inline["data"])
            if b:
                out.append((b, str(inline.get("mimeType") or inline.get("mime_type") or sniff_mime(b))))
            return
        for k, v in node.items():
            if k in ("input", "usage", "usage_metadata", "usageMetadata"):
                continue
            _walk_images(v, out, skip_thoughts)
    elif isinstance(node, list):
        for v in node:
            _walk_images(v, out, skip_thoughts)


def extract_images(resp: dict) -> list[tuple[bytes, str]]:
    """Generated images in a response, final output first.

    Documented path (AI Studio): steps[type == model_output].content[type == image].data.
    Falls back to output_image / outputs / generateContent-style candidates, and as a
    last resort to any image block anywhere except thought steps and the echoed input."""
    found: list = []
    steps = resp.get("steps")
    if isinstance(steps, list):
        # documented shape: only model_output steps hold the result.  Never fall back to
        # other steps - they include the echoed input images and thinking drafts.
        for st in steps:
            if isinstance(st, dict) and str(st.get("type", "")).lower() == "model_output":
                _walk_images(st.get("content"), found)
        return found
    if not found:
        for key in ("output_image", "outputImage", "outputs", "output", "candidates"):
            if key in resp:
                _walk_images(resp[key], found)
                if found:
                    break
    if not found:
        _walk_images(resp, found)
    return found


def extract_text(resp: dict) -> str:
    texts: list[str] = []
    if isinstance(resp.get("output_text"), str) and resp["output_text"].strip():
        return resp["output_text"].strip()

    def walk(node):
        if isinstance(node, dict):
            t = str(node.get("type", "")).lower()
            if t == "thought" or node.get("thought") is True:
                return
            if t == "text" and isinstance(node.get("text"), str):
                texts.append(node["text"])
                return
            if "text" in node and isinstance(node["text"], str) and "type" not in node:
                texts.append(node["text"])
                return
            for k, v in node.items():
                if k not in ("input", "usage", "usage_metadata", "usageMetadata"):
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    steps = resp.get("steps")
    walk([s for s in steps if isinstance(s, dict) and str(s.get("type", "")).lower() == "model_output"]
         if isinstance(steps, list) else resp)
    return "\n".join(t.strip() for t in texts if t.strip())


def _find_reason(resp) -> str:
    """Any finish / block / safety reason mentioned in the response (for refusal messages)."""
    keys = ("finish_reason", "finishReason", "block_reason", "blockReason", "blocked_reason",
            "safety_reason", "status_reason")
    hits: list[str] = []

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in keys and isinstance(v, str) and v.upper() not in ("STOP", "FINISH_REASON_UNSPECIFIED"):
                    hits.append(f"{k}={v}")
                elif k in ("input",):
                    continue
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(resp)
    return ", ".join(dict.fromkeys(hits))


def _http_error(status: int, body: str) -> NB3Error:
    msg, st = "", ""
    try:
        j = json.loads(body)
        e = j.get("error", j) if isinstance(j, dict) else {}
        if isinstance(e, dict):
            msg = str(e.get("message") or "")
            st = str(e.get("status") or e.get("code") or "")
    except Exception:
        msg = body.strip()[:400]
    low = (msg + " " + st).lower()
    if status in (401, 403) or "api key not valid" in low or "api_key_invalid" in low or "permission" in low:
        hint = ("The API key was rejected. Check it under 'API key…'. Nano Banana 3 needs a key from a "
                "Google AI Studio project with billing enabled (paid tier).")
        return NB3Error(f"{hint}\n\nServer said: {msg or st or status}", "auth", status, body)
    if status == 429 or "resource_exhausted" in low or "quota" in low:
        return NB3Error("Quota / rate limit reached (HTTP 429). Free-tier keys usually have no Nano Banana 3 "
                        f"quota; with billing enabled, wait a minute and retry.\n\nServer said: {msg or st}",
                        "quota", status, body)
    if status == 404:
        return NB3Error(f"Model or endpoint not found (HTTP 404). The model id may have changed.\n\n"
                        f"Server said: {msg or st}", "bad_request", status, body)
    if 400 <= status < 500:
        kind = "refused" if any(w in low for w in ("safety", "blocked", "policy", "prohibited")) else "bad_request"
        return NB3Error(f"Request rejected (HTTP {status}).\n\nServer said: {msg or st or body[:400]}",
                        kind, status, body)
    return NB3Error(f"Google server error (HTTP {status}); try again in a moment.\n\nServer said: {msg or st}",
                    "server", status, body)


def _send(req: urllib.request.Request, timeout: float, opener) -> dict:
    op = opener.open if opener is not None else urllib.request.urlopen
    try:
        with op(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        raise _http_error(e.code, body) from None
    except (socket.timeout, TimeoutError):
        raise NB3Error(f"No answer within {int(timeout)} s. Large sizes and high thinking take longer; "
                       "try 1K or retry.", "timeout") from None
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), (socket.timeout, TimeoutError)):
            raise NB3Error(f"No answer within {int(timeout)} s.", "timeout") from None
        raise NB3Error(f"Network error: {getattr(e, 'reason', e)}", "network") from None
    except (OSError, http.client.HTTPException) as e:     # dropped connection, reset, short read
        raise NB3Error(f"Network error: the connection was dropped ({type(e).__name__}: {e}). "
                       "Try again.", "network") from None
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        raise NB3Error("The server sent a response that is not JSON.", "server", detail=raw[:400].decode(
            "utf-8", "replace")) from None


def _headers(api_key: str) -> dict:
    return {"Content-Type": "application/json", "x-goog-api-key": api_key, "Api-Revision": API_REVISION,
            "User-Agent": "fe-portrait-maker/1.0"}


def generate(api_key: str, prompt: str, images: list, *, aspect_ratio: str | None = "1:1",
             image_size: str = "1K", thinking_level: str | None = None, model: str = MODEL,
             timeout: float = DEFAULT_TIMEOUT, opener=None, cancel=None) -> NB3Result:
    """Run one image edit.  images: list of (label, bytes, mime).  Blocking - call it
    from a worker thread.  cancel: optional callable returning True to stop polling."""
    if not api_key:
        raise NB3Error("No API key set.", "auth")
    t0 = time.perf_counter()
    body = build_request(prompt, images, aspect_ratio=aspect_ratio, image_size=image_size,
                         thinking_level=thinking_level, model=model)
    req = urllib.request.Request(f"{API_BASE}/interactions", data=json.dumps(body).encode("utf-8"),
                                 headers=_headers(api_key), method="POST")
    resp = _send(req, timeout, opener)
    if isinstance(resp, dict) and isinstance(resp.get("error"), dict):
        e = resp["error"]
        raise _http_error(int(e.get("code") or 400) if str(e.get("code", "")).isdigit() else 400,
                          json.dumps(resp))
    # a synchronous call should come back completed; poll if it did not
    iid = str(resp.get("id") or resp.get("name") or "")
    status = str(resp.get("status") or "").lower()
    while status in ("queued", "in_progress", "running", "pending") and iid:
        if cancel is not None and cancel():
            raise NB3Error("Cancelled.", "network")
        if time.perf_counter() - t0 > timeout:
            raise NB3Error(f"No result within {int(timeout)} s.", "timeout")
        time.sleep(3.0)
        path = iid if iid.startswith("interactions/") else f"interactions/{iid}"
        resp = _send(urllib.request.Request(f"{API_BASE}/{path}", headers=_headers(api_key), method="GET"),
                     timeout, opener)
        status = str(resp.get("status") or "").lower()
    if status in ("failed", "cancelled", "canceled", "error"):
        raise NB3Error(f"Generation {status}. {_find_reason(resp)}".strip(), "server",
                       detail=json.dumps(resp)[:2000])
    imgs = extract_images(resp)
    text = extract_text(resp)
    if not imgs:
        why = _find_reason(resp)
        msg = "No image came back - the request was probably refused (safety filters) or the model only answered in text."
        if why:
            msg += f"\n\nReason: {why}"
        if text:
            msg += f"\n\nModel said: {text[:800]}"
        raise NB3Error(msg, "refused" if why or text else "no_image", detail=json.dumps(_strip_b64(resp))[:4000])
    pngs, mimes = [], []
    for b, m in imgs:            # one undecodable extra image must not lose a good result
        try:
            pngs.append(to_png(b))
            mimes.append(m)
        except Exception:
            continue
    if not pngs:
        raise NB3Error("The image the API sent could not be decoded.", "no_image",
                       detail=json.dumps(_strip_b64(resp))[:4000])
    return NB3Result(png=pngs[0], source_mime=mimes[0], text=text, interaction_id=iid,
                     extra_images=pngs[1:], elapsed=time.perf_counter() - t0)


def _strip_b64(node):
    """Copy of a response with long base64 strings shortened (for logs)."""
    if isinstance(node, dict):
        return {k: (f"<{len(v)} chars>" if isinstance(v, str) and len(v) > 200 else _strip_b64(v))
                for k, v in node.items()}
    if isinstance(node, list):
        return [_strip_b64(v) for v in node]
    return node


def check_key(api_key: str, model: str = MODEL, timeout: float = 20.0, opener=None) -> str:
    """Free metadata call (GET models/<model>) to validate a key.  Returns the model's
    display name; raises NB3Error (auth / quota / bad_request / network)."""
    if not api_key:
        raise NB3Error("No API key set.", "auth")
    req = urllib.request.Request(f"{API_BASE}/models/{model}", headers=_headers(api_key), method="GET")
    resp = _send(req, timeout, opener)
    return str(resp.get("displayName") or resp.get("display_name") or resp.get("name") or model)
