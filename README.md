# FEPortMaker

Prepare **128 × 112 Fire Emblem portrait sheets**, adjust their palettes, and check blinks and speech before saving. Sprite Cleaner and Preview work offline. The optional Portrait Maker tab sends edits to Google's Nano Banana 3 using your own paid Gemini API key.

**[Download v0.96.0 for Linux and Steam Deck](https://github.com/Klokinator/FEPortMaker/releases/download/v0.96.0/FEPortMaker-v0.96.0-linux-x86_64.tar.gz)** · [Windows ZIP](Builds/FEPortMaker%20v0.96.0.zip) · [All builds](Builds/) · [User guide](docs/Guide.md)

## Run on Linux or Steam Deck

Switch to **Desktop Mode** on Steam Deck. Extract the Linux archive into your Home folder, open the extracted folder and launch **FEPortMaker**. Keep the adjacent `_internal` folder in place. Python and the editor libraries are included. See the [Linux guide](docs/Linux.md) for permissions, controls and file locations.

## Run on Windows

1. Install [Python 3.10 or newer](https://www.python.org/downloads/) with Tcl/Tk and the Python launcher or PATH option enabled.
2. Download the release ZIP and extract the entire folder somewhere writable.
3. Double-click **Run FE Portrait Maker.bat**. On first launch it creates a local Python environment and installs dependencies over the internet. You can also drop an image onto the launcher.

Press **F1** or click **Help** in any tab for instructions and keyboard shortcuts. If startup fails, check `error.log` in the app folder.

## Clean a portrait

1. Open **Sprite Cleaner** and drop in a portrait sheet or a square render of the full GBA layout. A square render is sampled on a 128 × 128 grid. The bottom 16 rows are discarded.
2. Start with **Image Colors** to sample shades from the portrait. Choose Elibe (FE6/7) or Magvel (FE8) for the outline and optional game palettes. Select a role and click each region to add it. **Ctrl+click** removes a region. The role stays selected until you switch.
3. Open **Preview** and enable **Compare before and after cleanup**. Pause and step through poses with the arrow keys. Use **Highlight changes** to spot flicker. If a drawn eyelid looks wrong, compare with **Repair weak blinks** switched off.
4. Return to **Sprite Cleaner** and press **Ctrl+S**. **Save palette** also exports `.hex` or `.gpl`.

| Output | Palette | PNG |
| --- | --- | --- |
| GBA (default) | 16 slots including the background at index 0 | Indexed, `_fe.png` |
| Custom Engine | Supports additional colours and roles | Indexed through 256 colours, then RGB, `_custom.png` |

## Edit an existing portrait

In **Portrait Maker**, choose **Description** for written instructions alone or **Reference** to include full-body art. Review **Preview final** before generating. Each **Generate** request is a paid call. The upload setting can enlarge a 128 × 128 sheet to 1024 × 1024 with nearest-neighbour sampling.

For a costume edit that changed the hair or skin colours, send the original generation from **History** to Sprite Cleaner and choose **Use Original Palette**. Use **From PNG** to select a source sheet manually. Restoring colours cannot recover detail that disappeared from the drawing. Enable **Custom Engine** to keep a source palette above 16 colours.

## Local files and privacy

Generated images and prompt history stay in `nb3_outputs/`. Preferences and drafts live in `fe_settings.json` and `nb3_settings.json`. Windows keeps these files in the app folder. Linux uses [per-user directories](docs/Linux.md#local-data). The editor stores the Gemini key in the user profile. It also accepts `GEMINI_API_KEY` or `GOOGLE_API_KEY`.

Git ignores local history, image exports, previews, settings, logs and virtual environments. Share a package from [GitHub Releases](https://github.com/Klokinator/FEPortMaker/releases). Back up your history and preferences before replacing an installation.

## Development

From the repository root on Windows, run the following in PowerShell.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe fe_app.py
.\.venv\Scripts\python.exe tools/run_tests.py
```

Tests use a graphical desktop and mock the Gemini requests. See the [build instructions](Builds/README.md) for packaging a release.

## Credits

The game palettes come from the GBA Fire Emblem portrait sheet in `data/`. Blade compiled the hair and skin references, with the skin body by AK. The Fire Emblem Creation Kit informed the animation timing and frame layout.

The OKLab conversion functions are from Retro Diffusion Pixel Art Fixer by Astropulse, LLC and retain their [MIT notice](licenses/OKLab-MIT.txt).
