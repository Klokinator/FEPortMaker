# FEPortMaker builds

**Linux and Steam Deck** users can [download the standalone x86-64 archive](https://github.com/Klokinator/FEPortMaker/releases/download/v0.96.0/FEPortMaker-v0.96.0-linux-x86_64.tar.gz). Extract it into your Home folder and launch **FEPortMaker** in Desktop Mode. See the [Linux guide](../docs/Linux.md).

**Windows** users can download a ZIP below, extract it, and run **Run FE Portrait Maker.bat**. Install Python 3.10 or newer with Tk first. The launcher downloads the Python dependencies on first use.

| Version | Changes |
| --- | --- |
| [v0.96.0](FEPortMaker%20v0.96.0.zip) | [Linux and Steam Deck build](https://github.com/Klokinator/FEPortMaker/releases/download/v0.96.0/FEPortMaker-v0.96.0-linux-x86_64.tar.gz) with bundled libraries, trackpad scrolling and per-user storage. Windows ZIP included. |
| [v0.95.4](FEPortMaker%20v0.95.4.zip) | Sprite Cleaner keeps the selected role active and adds regions with each click. Auto-advance is now optional. |
| [v0.95.3](FEPortMaker%20v0.95.3.zip) | Portrait Maker checks the 16-colour limit only on the GBA Portrait. Full-body references can use any palette. |
| [v0.95.2](FEPortMaker%20v0.95.2.zip) | Resizable help for all three tabs, keyboard shortcuts and a smaller installation without OpenCV. Includes the v0.95.1 half-blink fixes. |

## Publish another build

1. Update the version in `APP_TITLE` in `fe_app.py`. Update the download link in the main README and add a row above.
2. Run `python tools/run_tests.py` from the repository root with the project environment active.
3. Run `python tools/build_release.py` for the Windows ZIP. It reads the version from the app and refuses to overwrite an existing build.
4. Run **Linux and Steam Deck build** in GitHub Actions on the release commit. The workflow also runs on pushes to `release/linux`. It builds on Ubuntu 22.04 and tests the extracted program at 1280 × 800. To reproduce locally, use a clean x86-64 Linux environment with Python 3.12 and Tk, install `tools/requirements-linux.txt`, then run `python tools/build_linux.py`.
5. Check startup, Help, Preview and PNG export. Commit the Windows ZIP with the documentation. Attach both the Windows ZIP and the Linux tar.gz inside the Actions artifact to the GitHub release. Keep the large Linux binary in Releases.

Keep previous versions available for users who need to roll back. Never package the entire working directory. Local history can contain prompts and file paths.
