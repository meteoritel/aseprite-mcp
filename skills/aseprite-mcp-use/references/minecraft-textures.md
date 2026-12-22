# Minecraft Java Edition Texture & GUI Guide

Consult this reference when authoring Minecraft Java Edition item/block textures, armor/equipment sets, animated strips, or HUD/GUI panels. For general pixel craft, 1× defect diagnosis, and seamless tile checks, see [Pixel Art Craft](pixel-art-craft.md); for general animation authoring and QA, see [Animation & Spritesheets](animation-and-spritesheets.md).

## Disambiguate Deliverable Scope First

When a request asks for a **Minecraft armor or equipment set**, confirm which resource-pack artifact is needed before initializing the canvas:

- **Inventory item icons (`16x16`)**: `textures/item/<piece>.png` (helmet, chestplate, leggings, boots icons displayed in hotbar/inventory).
- **Worn entity armor maps (`64x32`)**: `textures/models/armor/<name>_layer_1.png` (helmet, chestplate, boots) and `<name>_layer_2.png` (leggings) UV-mapped onto the player armor model.

## JAPPA Style & Resolution Guidelines

### `16x16` Item Icons & Standard Blocks

- **Vanilla 1× side-by-side calibration**: Compare against a same-version, same-use vanilla texture at `scale=1` over `mc_hud` and `mc_slot` backgrounds to check silhouette footprint, major value shapes, and contrast against neighboring pack assets.

Requires an existing item `.aseprite` project and vanilla reference PNG:

**Example (`review_contact_sheet`)**:

```json
{"filenames": ["D:/art/item.aseprite", "D:/art/vanilla_ref.png"], "scale": 1, "backgrounds": ["mc_hud", "mc_slot"]}
```

- **Soft color density reference**: Start with roughly up to 8 visible colors for a standalone `16x16` item icon, up to 16 for a standard block face, or 16–28 for a `32x32` asset. Confirm each color separates two planes at 1×.
- **Margins & lighting**: Leave 1–2px transparent breathing room around `16x16` item icons unless the item deliberately extends to corners (e.g., long swords/tools). Anchor primary icon light from top-left and apply selective colored outlines (darker/cooler than adjacent fill) instead of uniform heavy `#000000` borders.
- **Material cues**:
  - **Fur / plush / cloth**: Break rigid straight contour runs with 1px stepped notches and soft cool-tinted shadow transitions (`generate_color_ramp` with default `tone_mode="cool_shadow"`).
  - **Metal / gem / glass**: Use crisp specular highlights and higher value contrast between midtone and highlight steps.
  - **Wood / stone**: Follow directional grain clusters; reserve Bayer dithering (`apply_dither_pattern`) for larger surfaces or tightly scoped regions so small icons stay crisp.

### `32x32+` Textures & GUI Surfaces

- Block broad silhouettes and borders with `draw_geometry` (polygon or path) or `draw_bevel_panel`, add gradients/dither for surface variation, and finish edges with localized `draw_sprite_maps` edits.

## Single-Canvas Item/Armor Set Workflow (Slices + `layer_groups`)

Author multi-piece `16x16` sets on **one stacked canvas** (`16x64` or `64x16`) so palette harmony, outline weight, and piece proportions match directly:

1. **Init with isolated per-piece groups**: Call `create_canvas` (`width=16, height=64`, absolute path or workspace-relative path when `ASEPRITE_MCP_WORKSPACE` is configured) with one `layer_groups` entry per piece (`helmet`, `chestplate`, `leggings`, `boots`, each containing `["base", "shade", "highlight", "accents", "outline"]`) and an optional stored `palette`.

Creates a new `16x64` grouped armor-set project:

**Example (`create_canvas`)**:

```json
{"width": 16, "height": 64, "filename": "D:/art/cat_set.aseprite", "layer_groups": [{"name": "helmet", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "chestplate", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "leggings", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "boots", "layers": ["base", "shade", "highlight", "accents", "outline"]}], "palette": ["#1E1428", "#6DC2CA", "#DEEED6"]}
```

2. **Draw with slice origin offsets**: Target explicit group paths (`["chestplate", "base"]`) with `y` offsets (`0`, `16`, `32`, `48` for `16x64`). Keep every edit bounded within each `16x16` cell and scope layer FX (`outline_cel`, `drop_shadow`) to single-piece group layers so neighboring slices stay untouched.
3. **Define named slices**: Run `call_tool` -> `create_slice` for each region (`cat_helmet` at `y=0`, `cat_chestplate` at `y=16`, `cat_leggings` at `y=32`, `cat_boots` at `y=48`, each `16x16`).
4. **Compare whole canvas & side-by-side slices**: Run `review_frame` (`frame_index=1`, `grid_mode="none"`) on the full `16x64` sheet, or compare slices side-by-side with `review_contact_sheet` (`filename`, `slice_names`, `backgrounds=["mc_hud", "mc_slot", "mc_dark", "checker"]`).
5. **Batch deliver or split a variant project**: Run `call_tool` -> `export_slices_to_minecraft` on the single-frame project (default `emit_mcmeta="always"` emits `<slice>.png` and empty `{}` `<slice>.png.mcmeta` per slice; pass `emit_mcmeta="auto"` to omit empty sidecars for static PNGs and reject conflicting animation metadata). Under `png_encoding`, each slice PNG is encoded independently; `"indexed"` fails atomically without publishing any slice when any slice exceeds 256 distinct RGBA entries. To extract one chosen slice and layer group into a standalone editable `.aseprite` project (keeping the full slice frame, transparent padding, layers, and palette), use `call_tool` -> `export_slice_project`.

Requires an existing single-frame `.aseprite` project with the named slices defined:

**Example (`call_tool` -> `export_slices_to_minecraft`)**:

```json
{"name": "export_slices_to_minecraft", "arguments": {"filename": "D:/art/cat_set.aseprite", "output_directory": "D:/pack/assets/example/textures/item", "slice_names": ["cat_helmet", "cat_chestplate", "cat_leggings", "cat_boots"]}}
```

## MC GUI Authoring & Multi-Background Preview

- **Author MC slots & frames**:
  - Pass `width` and `height` to `call_tool` -> `draw_bevel_panel`, such as `width=18, height=18` for a slot. Use `preset="mc_slot"` for `#8B8B8B` fill, `#373737` top-left bevel, and `#FFFFFF` bottom-right bevel; `preset="mc_panel"` for a `#C6C6C6` panel with a `cut_1px` `#000000` border and 2px bevel; or `preset="mc_button"` for a button.
  - For custom reusable UI textures, mark center stretch bounds with `create_slice` + `set_slice_center` and render arbitrary panel dimensions via `call_tool` -> `draw_nine_slice_panel`.
- **Preview presets**:
  - `mc_hud`: Dark HUD panel background (`#303034`).
  - `mc_slot`: Standard inventory slot gray (`#8B8B8B`).
  - `mc_dark`: Deep dark background (`#0E161C`).

Requires an existing item `.aseprite` project with frame 1:

**Example (`review_frame`)**:

```json
{"filename": "D:/art/item.aseprite", "frame_index": 1, "backgrounds": ["mc_dark", "mc_slot", "light", "checker"], "preview_scale": "auto", "thumbnail_sizes": ["native", 32], "grid_mode": "none"}
```

## Minecraft-Specific Asset Checks

- **Connected textures (CTM)**: Beyond single-tile `tile_preview=true` and `checks=["seams"]` (see [Pixel Art Craft](pixel-art-craft.md)), assemble actual configured tiles in an editable proof to verify isolated, horizontal, vertical, and supported corner joins.
- **Entity UVs & worn armor**: Verify texel density and face orientation on the target model. Re-check every face sharing UV coordinates after localized edits, and inspect all six viewing directions—the top-left of a flat UV sheet is not the universal light direction for every 3D face.
- **Animated blocks & fluids**: Check `still` and `flowing` variants at their respective display scales for flow direction, speed, and loop wrap-around (see [Animation & Spritesheets](animation-and-spritesheets.md)), and confirm playback order/timing in-game.

## Java Edition Delivery Rules

- **Single static or animated texture (`export_minecraft_texture`)**:
  - `frame_index` selects a single frame and `tag_name` selects a tag; pass at most one of these to choose a subset (omitting both selects the full timeline).
  - A single selected frame produces a canvas-sized `.png`; pass `emit_mcmeta="always"` to also write an empty `{}` `.png.mcmeta` sidecar.
  - Multiple selected frames produce an unpadded vertical strip with `.png.mcmeta` using 0-based strip indices and exact game ticks. Set `duration_ms` to a positive multiple of 50 using `call_tool` -> `set_frame_durations` or the core `set_frame_duration_all` tool.
  - For `png_encoding` (`default` / `auto` / `indexed`, see [SKILL.md](../SKILL.md)), animated strips choose one shared palette for the entire strip after frame layout and `.png.mcmeta` timing are fixed.
- **Mod icons / documentation renders**: Use `export_frame` (e.g., `scale=4`) or `export_sprite` rather than `export_minecraft_texture`.

### Vanilla GUI Sprite Delivery (Java Edition 1.20.2+)

Java Edition **1.20.2** introduced individual vanilla GUI sprites under `assets/<namespace>/textures/gui/sprites/` and `gui.scaling` in the adjacent `<sprite>.png.mcmeta`. Use the target version's sprite path and scaling dimensions for vanilla replacements. For older versions, follow the target version's GUI texture layout. [1.20.2 resource pack changes](https://minecraft.wiki/w/Java_Edition_1.20.2) · [Vanilla 1.20.2 button metadata](https://raw.githubusercontent.com/InventivetalentDev/minecraft-assets/1.20.2/assets/minecraft/textures/gui/sprites/widget/button.png.mcmeta)

For a 1× nine-slice GUI sprite, author the slice at the target sprite's logical size and set its slice-relative center with `set_slice_center`. Discover `export_minecraft_gui_sprites` and pass the GUI sprite root as `output_directory`. Supply each exact `slice_name` and its lowercase `resource_path` such as `widget/button`. The tool writes each PNG and its adjacent `.png.mcmeta` with `gui.scaling` set to `nine_slice`. `png_encoding` works per sprite and never changes the scaling metadata. Use `export_slices_to_minecraft` for flat lowercase static textures with empty sidecars.
