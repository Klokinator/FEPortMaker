"""Create a portable FEPortMaker source ZIP from an explicit list of release files."""
import hashlib
import io
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "Run FE Portrait Maker.bat", "requirements.txt", "docs/Guide.md", "docs/Linux.md",
    "fe_app.py", "fe_colours.py", "fe_dnd.py", "fe_editing.py", "fe_frames.py",
    "fe_help.py", "fe_image.py", "fe_library.py", "fe_oklab.py", "fe_paths.py", "fe_portrait.py",
    "fe_preview.py", "fe_ui.py", "nb3_client.py", "nb3_tab.py",
    "licenses/OKLab-MIT.txt", "data/fe_ramps.json", "data/ref_ramps.json",
    "data/gbafe_sheet.png", "data/refs/blade_hair.png", "data/refs/blade_skin.png",
)
PRIVATE = re.compile(rb"AIza[\w-]{30,}|-----BEGIN [\w ]*PRIVATE KEY-----|[A-Z]:[\\/]+Users[\\/]+", re.I)


def build():
    source = (ROOT / "fe_app.py").read_text(encoding="utf-8")
    version = re.search(r'^APP_TITLE = "FE Portrait Maker (v\d+\.\d+(?:\.\d+)?)"$', source, re.M)
    if not version:
        raise ValueError("Set a release version in fe_app.py")
    folder = "FEPortMaker " + version[1]
    output = ROOT / "Builds" / (folder + ".zip")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    # A release has no repository, development tools or other builds.
    readme = readme.split("## Development")[0] + "## Credits" + readme.split("## Credits")[1]
    readme = re.sub(r"^\*\*\[Download .*$", "[User guide](docs/Guide.md)", readme, flags=re.M)
    contents = {name: (ROOT / name).read_bytes() for name in FILES}
    contents["README.md"] = readme.encode("utf-8")
    contents["START HERE.txt"] = (
        folder + "\r\n\r\nExtract the entire ZIP. Install Python 3.10 or newer with Tk.\r\n"
        "Double-click Run FE Portrait Maker.bat. First launch needs internet access.\r\n"
        "Press F1 for help. Only the optional AI editor needs a paid Gemini key.\r\n"
    ).encode("utf-8")
    buf = io.BytesIO()
    with ZipFile(buf, "w") as archive:
        for name, data in contents.items():
            if PRIVATE.search(data):
                raise ValueError(f"Review possible private data in {name}")
            if not name.endswith(".png"):
                data = data.replace(b"\r\n", b"\n")
                if name.endswith((".bat", ".txt")):
                    data = data.replace(b"\n", b"\r\n")
            entry = ZipInfo(f"{folder}/{name}")
            entry.create_system = 0
            entry.external_attr = 32
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(buf) as archive:
        if archive.testzip() is not None:
            raise ValueError("Release ZIP failed integrity check")
    output.parent.mkdir(exist_ok=True)
    with output.open("xb") as f:
        f.write(buf.getvalue())
    print(output.name, hashlib.sha256(buf.getvalue()).hexdigest())


if __name__ == "__main__":
    build()
