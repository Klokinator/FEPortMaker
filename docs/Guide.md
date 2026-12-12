# FEPortMaker guide

Press **F1** in any tab to open its help. The guide stays open while you work. Choose **Shortcuts** for a quick reference, or press **Esc** to close it.

## Portrait Maker

Skip this tab if you already have an image to clean. Each **Generate** request sends your prompt and selected images to Google's Nano Banana 3 and uses a paid Gemini API call.

### Set up AI editing

Open **API key** and enter a key from a [Google AI Studio](https://aistudio.google.com/apikey) project with billing enabled. **Test** checks the connection. The key is stored in your user profile under `%APPDATA%\FE Portrait Maker\gemini_api_key.txt` on Windows or `~/.config/fe-portrait-maker/gemini_api_key.txt` by default on Linux. The app also accepts the environment variables `GEMINI_API_KEY` and `GOOGLE_API_KEY`.

### Choose an input size

Open the base portrait or drop it on the GBA Portrait panel. Only the GBA Portrait panel warns when the sheet exceeds 16 colours. Full-body reference art can use any number of colours. For a custom game with a larger palette, enable **Custom Engine** beside **Pad to square**.

**Upload** controls the base portrait sent to the model. The dimensions below the portrait show the actual input size.

| Upload for a 128 × 112 sheet | Pad to square on | Pad to square off |
| --- | --- | --- |
| Original size or 128 px wide | 128 × 128 | 128 × 112 |
| 1024 px wide | 1024 × 1024 | 1024 × 896 |

Padding adds background rows along the bottom. At 1024 px, each source pixel becomes an 8 × 8 block with its original colour and opacity. Shrinking larger images with nearest-neighbour sampling can lose fine detail.

### Write an edit

- **Description** sends your written instructions and the portrait. The full-body reference stays available in its own tab. Turn off **Include GBA layout and animation instructions** to use your exact wording.
- **Reference** sends the portrait and full-body art. Drop two files on the portrait panel to fill both inputs. The template uses `{portrait}`, `{reference}`, `{changes}` and `{palette}`. The last token follows the Custom Engine setting. Check any hard-coded colour limits in your own template.
- **Preview final** shows the assembled text before you send it. **Reset** restores the template. Switching tabs keeps each draft.

For a costume change, describe which details must stay in place.

> Change only the outfit to an archer's tunic. Reuse the existing colours for leather and trim. Keep the hair highlights, face, expression and silhouette unchanged. Match the outfit in the miniature and keep the blink and mouth frames aligned.

Tab and Shift+Tab move between fields. Ctrl+A selects the active field. Standard cut, copy, paste, undo and redo work in the prompt editor. Right-click or press Shift+F10 for the editing menu.

### Check a generation

**Generate** or **Ctrl+Enter** starts the request. **Output** sets the requested image size. **Aspect** defaults to square, and **Match portrait** follows the input proportions. History saves PNGs with their prompts and settings in `nb3_outputs/`. Google adds an invisible SynthID watermark to generated images.

Use **Frame overlay** to check alignment. Hold **Compare** to view the original. Double-click an image to zoom. Right-click a result to view its prompt. **Use as portrait** starts another edit and **Send to Sprite Cleaner** opens the result for cleanup. Reopening an existing result from History incurs no generation charge.

## Sprite Cleaner

Open a full portrait layout with **Ctrl+O**, drag it into the window, or drop it onto the Windows launcher. For square renders, the cleaner samples the dominant colour in each cell of a fixed 128 × 128 grid and removes the bottom 16 rows. Other shapes are scaled to 128 pixels wide, then cropped or padded from the top to 112 pixels tall.

**Live face** plays the current blinks and speech beside the sheet. Switch to **Source** or **Original** to select pixels on the input. You can also edit the cleaned sheet directly.

### Keep or replace a palette

| Goal | Control |
| --- | --- |
| Sample the portrait's own shading | **Image Colors** starts each role with its own shades, rounded to GBA 15-bit colour. |
| Use an existing sprite's exact colours | **Use Original Palette** follows the source recorded in History. **From PNG** lets you choose it directly. |
| Match a game | Choose **Elibe Colors** for FE6/FE7 or **Magvel Colors** for FE8. The game set supplies the outline and suggested ramps. |
| Switch every role together | Use the **Colours** toolbar menu. |
| Resume role editing after importing colours | **Back to Role Colors** restores the previous role settings. |

For outfit edits, start with the fresh render in History. Matching it to the original palette can restore colour relationships. A previously reduced export may already have lost parts of the shading.

The GBA palette has 16 slots including the background at index 0. Imported palettes preserve used indexed colours in file order, with the background moved to the first slot when identified. The sidebar reports omitted colours when a source exceeds the GBA budget.

**Custom Engine** is shared between Portrait Maker and Sprite Cleaner. It keeps extra shades and permits additional roles. Directly opening a 128 × 112 or 128 × 128 sheet in this mode uses the sheet's palette. A linked generation can use its source portrait automatically. Switch back to GBA to inspect the limited version, then re-enable Custom Engine to restore the full palette. Use the wheel or arrows to browse large palettes.

### Refine a role

A role groups shades of one material. A ramp is its ordered set of shades. A typical GBA setup reserves the background and outline, then assigns three hair shades, four skin shades, two eye shades, three Cloth A shades and two Cloth B shades. Unused slots can move between roles.

1. Choose a role with Up, Down or 1–9. Click a representative pixel on either image. **Tolerance** controls how far the selection spreads through connected colours. Background clicks are ignored.
2. Each click adds a region to the selected role. Mark all the hair patches, then select Eyes when you're ready. **Ctrl+click** removes a region and **Ctrl+Z** undoes the last edit. **Auto-advance** is off by default. Turn it on for the guided workflow, where a plain click replaces the example region, keeps related shading and moves to the next unfinished role. **Shift+click** always adds without advancing.
3. **Same colour in every frame** also selects matching pixels in the miniature, eyelids and mouths. Switch it off to select each copy separately.
4. Use **−** and **+** to adjust the colour count up to six per role. **Add role** offers Cloth C, Accent/Metal and Shared light. Eyes can use zero slots when their colours are shared. If the automatic selection missed the iris, click it directly.
5. Hover over a suggested ramp to enlarge its source. Choose a ramp to apply it. **Blade's ramps** adds community hair and skin references in either game set. A four-shade skin role can take four neighbouring shades from a five-shade ramp.
6. Press **P** to pick colours from the sheet, original render, full-body reference or another image. Drag a box to collect several shades at once. Double-click or right-click a role swatch to edit just that colour. **Game ramp** returns to a suggested palette.

**Alt+click** recolours a part with the active role's shades without allocating another slot. Try this on a hair tie or trim. Lower Tolerance if the colour spreads too far. Recolouring affects the clicked frame, so repeat the edit on the miniature if needed. **Ctrl+Alt+click** removes a recolour. **Clear recolours** removes all of them.

### Navigate and save

| Control | Action |
| --- | --- |
| Mouse wheel | Zoom at the cursor |
| Middle or right drag, or Space + left drag | Pan |
| F / G | Fit views / grid at 6× or higher |
| M / T / O | All masks / tint / original image |
| Ctrl+Z / Ctrl+Y | Undo / redo |
| Ctrl+S | Save PNG |

GBA exports use `_fe.png` and an indexed palette with 16 entries. Custom Engine uses `_custom.png` and keeps indexed colour through 256 entries, then switches to RGB. **Save palette** writes a HEX or GIMP palette. Palette import supports up to 16,384 distinct colours.

## Preview

**Use cleaner result** follows the active project. **Open sheet** or **Ctrl+O** loads a saved sheet for separate inspection. Return to the cleaner result to edit cleanup settings.

The largest view fits the available space at a whole-number zoom up to 8×. Its label shows the actual magnification. Turn off the 1× and 3× views or maximize the window for more room.

### Find a flicker

1. Turn on **Compare before and after cleanup**. Both sides use the same downscale, palette, pose and box positions. **Highlight changes** marks pixels that differ from the resting face. The highlight is only for display.
2. Click the face and press **Space** to pause. Use **Left** and **Right** or **Previous** and **Next** to step between distinct poses. Check the suspect pose at 8× and again at 1×. Try a contrasting background to see edge errors.
3. Turn off **Cycle all poses** and select a fixed eye or mouth pose. For a half-blink, choose **Half**, leave **Stabilize around eyes** on, and toggle **Repair weak blinks**. The status reports whether the original stroke was kept or a replacement was built.
4. Check the eye and mouth boxes. The frames are 32 × 16 pixels and their positions use 8-pixel tiles. A low match percentage can indicate misalignment. Enable **Show boxes** and drag at 3× or 8×, or enter X/Y coordinates. **Auto-detect** resets placement.

### Repair an individual frame

Stabilization starts with the resting face and retains detected eyelid or lip movement. It can realign small offsets and fill empty surroundings. Poorly matched frames may be left as drawn. Inspect tilted faces, partly hidden eyes and small highlights in the comparison.

Weak blink repair preserves a connected drawn stroke on either eye, including a one-pixel lid drop. It can reconstruct missing movement from the resting and closed poses and remove lid colour over hair or brows. Disable it when the original art looks better.

At 3× or higher, select **Eyes** or **Mouth** under **Paint**. Choose a single pose or all frames. Left-drag keeps aligned source pixels, right-drag restores face pixels and Shift+drag clears overrides. Green dots mark changes and red dots mark removals. Single-frame marks override shared marks. Undo and redo work on the active project.

Playback exits painting. Verify the edit in motion, then return to Sprite Cleaner to save.

### Animation timing

At 60 ticks per second, a blink holds the eyes open for 150 ticks, half-closed for three, closed for six and half-closed for three. Speech cycles closed, half, open and half for six ticks each. The normal closed mouth uses the resting face during playback. Its separate slot appears when explicitly selected for painting.

**Cycle all poses** plays six four-second scenes covering three eye poses with and without a smile. Each scene talks for two seconds. The open and half-open poses also blink. The map face appears at 3× and 1×.
