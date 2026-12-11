# Minecraft Java Edition Texture & GUI Guide

Consult this reference when authoring Minecraft Java Edition item/block textures, armor/equipment sets, animated strips, or HUD/GUI panels.

## Disambiguate Deliverable Scope First

When a request asks for a **Minecraft armor or equipment set**, confirm which resource-pack artifact is needed before initializing the canvas:

- **Inventory item icons (`16x16`)**: `textures/item/<piece>.png` (helmet, chestplate, leggings, boots icons displayed in hotbar/inventory).
- **Worn entity armor maps (`64x32`)**: `textures/models/armor/<name>_layer_1.png` (helmet, chestplate, boots) and `<name>_layer_2.png` (leggings) UV-mapped onto the player armor model.

## Craft Guidelines by Resolution

### `16x16` Item Icons

- **Margins & silhouette**: Leave 1-2px transparent breathing room around outer edges unless the item deliberately extends to corners (e.g., long swords/tools).
- **Lighting & outlines**: Anchor primary light from top-left and apply selective colored outlines (shift outline hue darker/cooler from adjacent fill) instead of uniform heavy black borders.
- **Material cues**:
  - **Fur / plush / cloth**: Break rigid straight contour runs with 1px stepped notches and soft cool-tinted shadow transitions (`generate_color_ramp` with default `tone_mode="cool_shadow"`).
  - **Metal / gem / glass**: Use crisp specular highlights and higher value contrast between midtone and highlight steps.
  - **Wood / stone**: Follow directional grain clusters; reserve Bayer dithering (`apply_dither_pattern`) for `>=32x32` surfaces or tightly scoped single-item regions so small icons stay crisp.

### `32x32+` Textures & GUI Surfaces

- Block broad silhouettes and borders with `draw_geometry`, `draw_polygon`, or `draw_bevel_panel`, add gradients/dither for surface variation, and finish edges with localized `draw_sprite_map` edits.

## Single-Canvas Item/Armor Set Workflow (Slices + `layer_groups`)

Author multi-piece `16x16` sets on **one stacked canvas** (`16x64` or `64x16`) so palette harmony, outline weight, and piece proportions match directly:

1. **Init with isolated per-piece groups**:
   `create_canvas` -> `{"width": 16, "height": 64, "filename": "D:/art/cat_set.aseprite", "layer_groups": [{"name": "helmet", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "chestplate", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "leggings", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "boots", "layers": ["base", "shade", "highlight", "accents", "outline"]}], "palette": [...]}`
2. **Draw with slice origin offsets**:
   Target explicit group paths (`["chestplate", "base"]`) with `y` offsets (`0`, `16`, `32`, `48` for `16x64`). Keep every edit bounded within each `16x16` cell and scope layer FX (`outline_cel`, `drop_shadow`) to single-piece group layers so neighboring slices stay untouched.
3. **Define named slices**:
   Run `call_tool` -> `create_slice` for each region (`cat_helmet` at `y=0`, `cat_chestplate` at `y=16`, `cat_leggings` at `y=32`, `cat_boots` at `y=48`, each `16x16`).
4. **Compare whole canvas & side-by-side slices**:
   Run `review_frame` on the full `16x64` sheet or `review_contact_sheet` with `{"filename": "D:/art/cat_set.aseprite", "slice_names": ["cat_helmet", "cat_chestplate", "cat_leggings", "cat_boots"], "backgrounds": ["mc_hud", "mc_slot", "mc_dark", "checker"]}`.
5. **Batch deliver**:
   Run `call_tool` -> `export_slices_to_minecraft` (`{"filename": "D:/art/cat_set.aseprite", "output_directory": "D:/pack/assets/<ns>/textures/item", "slice_names": ["cat_helmet", "cat_chestplate", "cat_leggings", "cat_boots"]}`) on single-frame projects (emits `<slice>.png` and `{}` `<slice>.png.mcmeta` per slice).

## MC GUI Authoring & Multi-Background Preview

- **Author MC slots & frames**:
  - `call_tool` -> `draw_bevel_panel` with `preset="mc_slot"` (`18x18` recessed slot: `#8B8B8B` fill, `#373737` top-left bevel, `#FFFFFF` bottom-right bevel), `preset="mc_panel"` (`#C6C6C6` panel with `cut_1px` `#000000` border and 2px highlight/shadow bevel), or `preset="mc_button"`.
  - For custom reusable UI textures, mark center stretch bounds with `create_slice` + `set_slice_center` and render arbitrary panel dimensions via `call_tool` -> `draw_nine_slice_panel`.
- **Preview presets**:
  - `mc_hud`: Dark HUD panel background (`#303034`).
  - `mc_slot`: Standard inventory slot gray (`#8B8B8B`).
  - `mc_dark`: Deep dark background (`#0E161C`).
  - Item/icon inspection: `review_frame` -> `{"filename": "D:/art/item.aseprite", "frame_index": 1, "backgrounds": ["mc_dark", "mc_slot", "light", "checker"], "preview_scale": "auto", "thumbnail_sizes": ["native", 32], "grid_mode": "none"}`.
  - Side-by-side reference check at 1×. Run `review_contact_sheet` with `{"filenames": ["D:/art/item.aseprite", "D:/art/vanilla_ref.png"], "scale": 1, "backgrounds": ["mc_hud", "mc_slot"]}`. Choose a reference from the target game version and the same asset use. Compare silhouette footprint, major value shapes, and contrast with neighboring pack assets.

## Review by Asset Use

- **JAPPA-style color density**. Use the original assets and the project's own palette as the guide. For an initial comparison, try up to roughly 16 visible colors for a standard block face, up to 8 for a standalone item icon, or 16–28 for a 32×32 asset. Check what each color contributes at the intended size.
- **Continuous block faces**. Set `region` to one complete tile and run `review_frame` on the target frame with `tile_preview=true` and `preview_scale="auto"`. Trace the major texture lines across the applicable axes and look for repeating spots. Use `call_tool` → `inspect_pixel_quality` with `checks=["seams"]` to locate differences. For connected textures, assemble the actual configured tiles in an editable proof and check isolated, horizontal, vertical, and supported corner combinations.
- **Entity UVs and worn armor**. Check texel density and orientation on the target model. Reinspect each face that shares UV coordinates after a localized edit. Rotate through the six viewing directions to check shared edges, face values, and how the game's lighting reads across surfaces.
- **Animated textures and fluids**. Review keys and the last-to-first transition with `review_contact_sheet(frame_indices=...)` or `call_tool` → `compare_frames`. Check that still and flowing assets retain their intended direction and speed at their own display scale. Verify the actual playback order and frame timing in the game or pack preview.

## Java Edition Delivery Rules

- **Single static or animated texture (`export_minecraft_texture`)**:
  - Single frame outputs a canvas-sized `.png`; pass `emit_mcmeta="always"` when an empty `{}` `.png.mcmeta` sidecar is required for a static frame.
  - Multi-frame timelines or `tag_name` export an unpadded vertical strip with `.png.mcmeta` using 0-based frame indices and exact game ticks (`duration_ms` MUST be a positive multiple of `50` ms via `set_frame_duration` / `set_frame_duration_all`).
- **Mod icons / documentation renders**: Use `export_frame` (`{"filename": "...", "frame_index": 1, "output_filename": "...", "scale": 4}`) or `export_sprite` rather than `export_minecraft_texture`.
