"""Build the standalone Linux x86-64 release from a clean virtual environment."""
import importlib.metadata as metadata
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

from build_release import FILES, PRIVATE, ROOT


def build():
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise SystemExit("Run on Linux x86-64. See Builds/README.md.")
    import tkinterdnd2
    source = (ROOT / "fe_app.py").read_text(encoding="utf-8")
    version = re.search(r'^APP_TITLE = "FE Portrait Maker (v[\d.]+)"$', source, re.M)[1]
    name = f"FEPortMaker-{version}-linux-x86_64"
    output = ROOT / "Builds" / (name + ".tar.gz")
    output.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        dnd = Path(tkinterdnd2.__file__).parent / "tkdnd/linux-x64"
        args = [sys.executable, "-m", "PyInstaller", "--onedir", "--noupx",
                "--name", "FEPortMaker", "--log-level", "WARN",
                "--hidden-import", "PIL._tkinter_finder",
                "--add-data", f"{dnd}:tkinterdnd2/tkdnd/linux-x64"]
        for file in FILES:
            path = ROOT / file
            if PRIVATE.search(path.read_bytes()):
                raise ValueError(f"Possible private data in {file}")
            if file.startswith("data/"):
                args.extend(["--add-data", f"{path}:{Path(file).parent}"])
        subprocess.run([*args, str(ROOT / "fe_app.py")], cwd=work, check=True)
        bundle = work / "dist" / "FEPortMaker"
        shutil.copyfile(ROOT / "docs/Linux.md", bundle / "START HERE.md")
        shutil.copyfile(ROOT / "docs/Guide.md", bundle / "Guide.md")
        shutil.copytree(ROOT / "licenses", bundle / "licenses")
        for package in ("numpy", "scipy", "Pillow", "tkinterdnd2", "pyinstaller"):
            dist = metadata.distribution(package)
            for file in dist.files:
                if file.name.lower().startswith(("license", "copying", "notice")):
                    target = bundle / "licenses" / package / str(file)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(dist.locate_file(file), target)
        for filename in ("LICENSE.txt", "LICENSE"):
            license_file = Path(os.__file__).parent / filename
            if license_file.is_file():
                shutil.copyfile(license_file, bundle / "licenses/python.txt")
                break
        archive = work / output.name
        with tarfile.open(archive, "w:gz", compresslevel=6) as tar:
            tar.add(bundle, arcname=name)
        with archive.open("rb") as src, output.open("xb") as dest:
            shutil.copyfileobj(src, dest)
    print(output)


if __name__ == "__main__":
    build()
