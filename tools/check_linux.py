"""Exercise the extracted release on a disposable X11 display with a window manager."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageGrab

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_fe_app import make_inputs


def check(executable):
    screenshots = ROOT / "build"
    screenshots.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="FE test ") as home:
        env = {key: value for key, value in os.environ.items()
               if key not in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "PYTHONPATH", "PYTHONHOME",
                              "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")}
        env["HOME"] = home
        _, render = make_inputs(home)
        process = subprocess.Popen([str(executable), str(render)], env=env, cwd=home)

        def wait_for(condition, description):
            for _ in range(150):
                if process.poll() is not None:
                    raise RuntimeError(f"Editor exited early with status {process.returncode}")
                if condition():
                    return
                time.sleep(0.1)
            raise TimeoutError(description)

        def key(combo):
            subprocess.run(["xdotool", "key", "--clearmodifiers", combo], check=True)
            time.sleep(0.4)

        def window(name):
            return subprocess.run(["xdotool", "search", "--onlyvisible", "--name", name],
                                  stdout=subprocess.DEVNULL).returncode == 0

        try:
            wait_for(lambda: window("FE Portrait Maker .*render.jpg"), "Load test portrait")
            time.sleep(0.6)
            ImageGrab.grab().save(screenshots / "cleaner.png")
            key("ctrl+s")
            wait_for(lambda: window("Save .*PNG"), "Open export dialog")
            key("Return")
            result = render.with_name("render_fe.png")
            wait_for(result.is_file, "Save PNG")
            with Image.open(result) as image:
                assert image.size == (128, 112) and image.mode == "P"
                image.load()
            for tab, x in (("preview", "315"), ("maker", "70")):
                subprocess.run(["xdotool", "search", "--onlyvisible", "--name",
                                "FE Portrait Maker .*render.jpg", "mousemove", "--window",
                                "%1", x, "18", "click", "1"], check=True)
                time.sleep(0.5)
                ImageGrab.grab().save(screenshots / (tab + ".png"))
            key("F1")
            assert window("FEPortMaker help")
            key("Escape")
            key("alt+F4")
            assert process.wait(timeout=8) == 0
            assert (Path(home) / ".config/fe-portrait-maker/fe_settings.json").exists()
            assert not (Path(home) / ".local/state/fe-portrait-maker/error.log").exists()
        finally:
            if process.poll() is None:
                ImageGrab.grab().save(screenshots / "failure.png")
                process.terminate()
                process.wait(timeout=5)
            for log in Path(home).rglob("error.log"):
                print(log.read_text()[-2000:])


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
