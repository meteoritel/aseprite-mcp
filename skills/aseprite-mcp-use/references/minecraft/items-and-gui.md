# Minecraft Java Edition items, armor, GUI and animated strips

For visual craft decisions use [Minecraft pixel art](pixel-art.md). For `dry_run`, `overwrite`, and `png_encoding` rules see [publication options](../static-delivery.md#publication-options).

## Single static item

- **New icon:** Start with the [first color pass](../../SKILL.md#first-color-pass-for-a-new-static-asset). In the inline `review`, compare `mc_slot_frame` and `mc_hud` at native size. For an oblique view, check that the top and near edge read as distinct planes before drawing spots, trim or glints. Keep covered pixels on the lower layer.
- **Inventory appearance:** For an existing icon use `review_frame` with the same backgrounds and `thumbnail_sizes=["native"]`. Set `save_preview_to` to keep a preview PNG beyond the session.
- **Image quality:** Use `inspect_pixel_quality` on the icon. Check `isolated.samples` against the decoration layer and `components` for detached islands; [interpret the coordinates](../pixel-art-craft.md#gate-3-backgrounds-quality-metrics--edit-boundaries) before any cleanup. Use model or plant review only for their in-world geometry.
- **Delivery:** Run `export_minecraft_texture` with `frame_index=1`, the intended `output_filename` and `dry_run=true`. Read each target’s `created`, `modified`, `unchanged` or `conflict` status. Resolve conflicts before publishing. To locate differing pixels, compare `get_sprite_map` for the PNG and the project (`composite=true`) over the same `region`, using a shared palette.

## Identify the target before laying out armor

An equipment set can mean inventory icons, worn textures, or both. Use the supplied target and pack layout, and clarify if the choice is unresolved and changes the canvas.

- Inventory icons commonly use separate 16×16 images under `textures/item/`. A set can share one editable slice project.
- Worn armor follows the target model's UV template. Match the version's actual paths, layers, and resolution. A pack using `textures/models/armor/<name>_layer_1.png` and `_layer_2.png` typically uses 64×32 maps for helmet/chestplate/boots and leggings respectively. Keep each template's padding and examine seams on the wearer.

## Single-canvas item and armor set workflow

Author multi-piece `16x16` sets on **one stacked canvas** (`16x64` or `64x16`) so palette harmony, outline weight, and piece proportions match directly:

1. **Init with isolated per-piece groups**: Call `create_canvas` (`width=16, height=64`, absolute path or workspace-relative path when `ASEPRITE_MCP_WORKSPACE` is configured) with one `layer_groups` entry per piece (`helmet`, `chestplate`, `leggings`, `boots`, each containing `["base", "shade", "highlight", "accents", "outline"]`) and an optional stored `palette`.

Creates a new `16x64` grouped armor-set project:

**Example (`create_canvas`)**:

```json
{"width": 16, "height": 64, "filename": "D:/art/cat_set.aseprite", "layer_groups": [{"name": "helmet", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "chestplate", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "leggings", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "boots", "layers": ["base", "shade", "highlight", "accents", "outline"]}], "palette": ["#1E1428", "#6DC2CA", "#DEEED6"]}
```

2. Define fixed slices with `create_slice` for each 16×16 cell, with `cat_helmet` at `y=0`, `cat_chestplate` at `y=16`, `cat_leggings` at `y=32`, and `cat_boots` at `y=48`.
3. Draw with the group path and slice together, e.g. `layer_name=["chestplate","base"]` and `slice_name="cat_chestplate"` inside a map. Coordinates start at the slice origin. Keep layer effects scoped to the same piece.
4. **Compare whole canvas & side-by-side slices**: Run `review_frame` (`frame_index=1`, `grid_mode="none"`) on the full `16x64` sheet, or compare slices side-by-side with `review_contact_sheet` (`filename`, `slice_names`, `backgrounds=["mc_hud", "mc_slot", "mc_dark", "checker"]`).
5. Use `export_slices_to_minecraft` for named item PNGs with empty sidecars. Use `export_slice_project` to extract an editable layered project with the full slice padding.

Requires an existing single-frame `.aseprite` project with the named slices defined:

**Example (`call_tool` -> `export_slices_to_minecraft`)**:

```json
{"name": "export_slices_to_minecraft", "arguments": {"filename": "D:/art/cat_set.aseprite", "output_directory": "D:/pack/assets/example/textures/item", "slice_names": ["cat_helmet", "cat_chestplate", "cat_leggings", "cat_boots"]}}
```

## MC GUI authoring and preview presets

- **Author MC slots & frames**:
  - Pass `width` and `height` to `call_tool` -> `draw_bevel_panel`, such as `width=18, height=18` for a slot. Use `preset="mc_slot"` for `#8B8B8B` fill, `#373737` top-left bevel, and `#FFFFFF` bottom-right bevel; `preset="mc_panel"` for a `#C6C6C6` panel with a `cut_1px` `#000000` border and 2px bevel; or `preset="mc_button"` for a button.
  - For custom reusable UI textures, mark center stretch bounds with `create_slice` + `set_slice_center` and render arbitrary panel dimensions via `call_tool` -> `draw_nine_slice_panel`.
- **Preview presets**:
  - `mc_hud`: Dark HUD panel background (`#303034`).
  - `mc_slot`: Flat inventory slot gray (`#8B8B8B`).
  - `mc_slot_frame`: Recessed inventory slot with authentic 1-texel `#373737` top-left and `#FFFFFF` bottom-right bevel borders around the artwork (e.g., `18x18` around a `16x16` icon, scaled nearest-neighbor without modifying source pixels).
  - `mc_dark`: Deep dark background (`#0E161C`).

Requires an existing item `.aseprite` project with frame 1:

**Example (`review_frame`)**:

```json
{"filename": "D:/art/item.aseprite", "frame_index": 1, "backgrounds": ["mc_dark", "mc_slot_frame", "light", "checker"], "preview_scale": "auto", "thumbnail_sizes": ["native", 32], "grid_mode": "none"}
```

## Java Edition 2D delivery

Use [publication options](../static-delivery.md#publication-options) to preview diffs and control overwrites. Minecraft exporters default to `overwrite="textures"`.

| Asset | Tool | Destination |
| --- | --- | --- |
| Static texture or looping animated strip | `export_minecraft_texture` | `output_filename` ending in `.png` |
| Lowercase item slices | `export_slices_to_minecraft` | Texture folder, one PNG per slice |
| GUI sprites | `export_minecraft_gui_sprites` | `textures/gui/sprites` |

For an animated strip, select `tag_name` or omit selectors for the full timeline. Use positive multiples of 50 ms for frame durations. The exporter writes frames vertically and records playback order and ticks in `.png.mcmeta`. Indexed strips share one palette. Use `review_frame` for a magnified view.

Use `frame_index` for a single texture. `emit_mcmeta="auto"` omits an empty sidecar and checks existing metadata; `"always"` plans `{}`. Single textures default to `"auto"` and item slices default to `"always"`. Slice and GUI receipts list paths under `data.textures`.

### Vanilla GUI sprite delivery (Java Edition 1.20.2+)

Java Edition **1.20.2** introduced individual vanilla GUI sprites under `assets/<namespace>/textures/gui/sprites/` and `gui.scaling` in the adjacent `<sprite>.png.mcmeta`. Use the target version's sprite path and scaling dimensions for vanilla replacements; for older versions, follow that version's GUI texture layout. [1.20.2 resource pack changes](https://minecraft.wiki/w/Java_Edition_1.20.2) · [Vanilla 1.20.2 button metadata](https://raw.githubusercontent.com/InventivetalentDev/minecraft-assets/1.20.2/assets/minecraft/textures/gui/sprites/widget/button.png.mcmeta)

Set the slice-relative center with `set_slice_center` at logical 1× size. Pass `minecraft_version` and map each `slice_name` to a lowercase `resource_path` such as `widget/button`. The exporter writes the sprite PNG and its adjacent `gui.scaling` nine-slice metadata.
