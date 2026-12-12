# FEPortMaker on Linux and Steam Deck

This build includes Python, Tk and the image processing libraries. It runs on x86-64 Linux desktops with glibc 2.35 or newer and X11 or XWayland.

## Start on Steam Deck

1. Switch to Desktop Mode. Download the **linux-x86_64.tar.gz** file from [GitHub Releases](https://github.com/Klokinator/FEPortMaker/releases).
2. In Dolphin, extract the archive into your Home folder. Keep the executable and its companion `_internal` directory together.
3. Open the extracted folder and launch **FEPortMaker**. If Dolphin asks, choose **Execute**. If the executable flag was lost, open Properties → Permissions and enable **Is executable**.
4. In Sprite Cleaner, open a portrait or drag one from Dolphin. Try Preview to check the animation. Choose **Save PNG** in Sprite Cleaner to export.

Use the trackpad as a mouse. **Steam + X** opens the on-screen keyboard while Steam is running. For additional room, maximize the window. The app uses desktop mouse and keyboard controls.

## Other Linux desktops

Extract the same archive and launch **FEPortMaker**. To start from a terminal, open it in the extracted folder and run `./FEPortMaker`. You can pass an image path as the first argument. Installations need neither root access nor a separate Python environment.

## Local data

You can replace the extracted folder when upgrading. By default the application writes user files in these locations.

| Files | Directory |
| --- | --- |
| Settings, drafts and optional Gemini key | `~/.config/fe-portrait-maker/` |
| Generated images and prompt history | `~/.local/share/fe-portrait-maker/nb3_outputs/` |
| Error log | `~/.local/state/fe-portrait-maker/` |

The application respects XDG directory overrides. Keep your key and history private. Only the optional AI editor needs a paid Gemini API key and internet access. See **Guide.md** for editing instructions.
