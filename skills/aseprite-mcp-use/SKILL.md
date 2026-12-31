---
name: aseprite-mcp-use
description: Author, edit, inspect, and export pixel art, animations, spritesheets, GIFs, UI atlases, and contact sheets with Aseprite MCP. Use for .aseprite/.ase projects, read-only raster references, and Minecraft Java Edition pixel art, blocks, plants, static JSON models, face UVs, items, and GUI sprites. Excludes general image conversion and server development.
---

# Aseprite MCP Workflow

## First color pass for a new static asset

1. Use `create_canvas` for semantic layers, nested groups or overlapping parts. Draw each part on its own layer, including pixels hidden behind other parts. Use `create_layered_sprite` only to split an already visible composite grid by symbol into simple top-level layers.
2. On the first `draw_sprite_maps` call, block in just the silhouette and large color planes. Attach `review` to see the committed colors immediately. At 1×, check the outline, facing direction, viewing angle and contrast on the target backgrounds.
3. Refine in another `draw_sprite_maps` pass. Adjust the big shapes first, then add shadows, highlights, spots and folds. `.` skips existing pixels; use `erase_transparent=true` only in a patch where dots should clear old pixels.
4. Choose `inspect_pixel_quality` checks for the question at hand. Review sampled coordinates at 1× before changing accents. Export the approved frame with `export_frame` or the matching delivery tool below.

For example, create a 10×10 canvas with `initial_layers=["base"]` and replace the path below with that project. This first pass tests the three visible faces before detailing the edges. Substitute your scene backgrounds for the inventory slot and HUD.

**Example (`draw_sprite_maps`)**:

```json
{
  "filename": "D:/art/icon.aseprite",
  "frame_index": 1,
  "palette": {"T": "#99E5CF", "L": "#439BA3", "R": "#334B78"},
  "maps": [{
    "layer_name": ["base"], "x": 1, "y": 1,
    "rows": ["...TT...", ".TTTTTT.", "LTTTTTTR", "LLLTTRRR", "LLLLRRRR", "LLLLRRRR", ".LLLRRR.", "...LR..."]
  }],
  "review": {
    "frame_index": 1, "backgrounds": ["mc_slot_frame", "mc_hud"],
    "thumbnail_sizes": ["native"], "grid_mode": "none"
  }
}
```

## Choose a task

### General workflows

| Goal | Start here |
| --- | --- |
| Shape, shade or diagnose a sprite, icon or tile | [Pixel art craft](references/pixel-art-craft.md) |
| Patch an existing project | `get_sprite_info` → review the exact layer and region → edit a copy of `cel.edit` → compare with `before_id`. |
| Compare files, frames or slices | [Contact sheets](#contact-sheets) |
| Merge projects, copy frames, animate or export GIFs/sheets | [Animation and spritesheets](references/animation-and-spritesheets.md) |
| Migrate a PNG atlas or patch selected UI PNG regions | [Atlas and UI migration](references/atlas-and-ui-migration.md) |
| Update static PNGs safely or check publication/encoding rules | [Static delivery](references/static-delivery.md) |

### Minecraft Java Edition

For any task that draws or critiques Minecraft artwork, read [Minecraft pixel art](references/minecraft/pixel-art.md) alongside the matching workflow below. For format-only inspection or delivery, open only the workflow you need.

| Asset or goal | Start here |
| --- | --- |
| Style calibration, material cues, lighting and Minecraft visual checks | [Minecraft pixel art](references/minecraft/pixel-art.md) |
| Items, armor icons or worn layers, GUI panels/sprites and animated strips | [Items, GUI and strips](references/minecraft/items-and-gui.md) |
| Opaque full cubes, tiled walls and single-block plants/crops | [Blocks and plants](references/minecraft/blocks-and-plants.md) |
| Custom block models, glass, face UVs or existing model JSON | [Static models and UVs](references/minecraft/models-and-uvs.md) |

## Tool calls

Search by intent with `search_tools`. For `ambiguous` or `fallback` results, compare `distinction` and `effect`. Fetch inputs with `search_tools(query="<exact name>", detail="call", limit=1)`. Use `detail="full"` for output schemas. Call direct tools by name and extensions through `call_tool(name=..., arguments=...)`. Check for a dedicated tool before using `run_lua_script`.

Use absolute paths unless `ASEPRITE_MCP_WORKSPACE` is set. Pass explicit paths for multiple projects or parallel calls. Follow `next` after filling `missing_args` with real content.

## Coordinates and slices

Frames start at 1. Use exact `layers[].path` arrays and reuse `region` objects with `x`, `y`, `width` and `height`. Omit `region` to filter a whole cel.

`create_slice` preserves fixed padding. `create_group_slices` uses visible bounds. Set `maps[].slice_name` in `draw_sprite_maps` or `slice_name` in `draw_geometry`, `outline_cel` and `drop_shadow` for local coordinates and clipping. Other drawing tools use canvas coordinates.

## Read-only review

Use `review_frame` for the visible composite or `preview_mode="layer"` for raw cels. To change visibility for subset comparisons, work on a `copy_sprite` copy. Use `save_preview_to` for persistent output.

- For visual checks set `grid_mode="none"`. Frame and inline previews default to `preview_scale="auto"` (largest fitting integer 1–8). A fixed integer requests that exact scale. The combined limit is 1,048,576 pixels across all output images. Auto, diagnostic and tiled layouts also observe a 2,000 px longest edge.
- For exact Alpha or connectivity checks up to 512×512, use [pixel quality checks](references/pixel-art-craft.md) with `checks=["alpha","components"]`. The preview scale does not affect measurements.

- `get_palette` reads stored colors. `get_color_stats` counts visible colors. `extract_palette` replaces a native project's stored palette.
- External PNG, BMP and WebP images open read-only on frame 1. Use `import_image_as_layer` to bring a raster into an RGB project.

### Contact sheets

Compare projects, GIFs or external rasters with `review_contact_sheet`. Pass exactly one selector (`filenames`, `frame_indices` or `slice_names`) and choose either `scale` (`"auto"` or 1–16; default 8 preserves relative source dimensions) or `panel_size` (uniform output panels; integer 1–16× under default `overflow_policy="wrap"`, or downscaled to fit oversized renders when `overflow_policy="fit_scale"` without `show_grid`), never both.

- `columns` sets items per background group. Default `overflow_policy="wrap"` keeps `>=1x` and wraps columns to fit budget; `"fit_scale"` keeps columns aligned and downscales below 1× (including oversized `panel_size` items when `show_grid=false`). Split sources or backgrounds if budget is still exceeded.
- Find installed fonts with `list_text_fonts` and pass `label_font` (such as `msyh.ttc` or `NotoSansCJK-Regular.ttc`) for non-ASCII titles. Titles preserve case and fall back to numbered `display_label` values when glyphs are missing.

Requires existing source files; replace `<local_cjk_font_from_list_text_fonts>` with a font name or `.ttf`/`.otf`/`.ttc` path installed on this host, and omit `save_preview_to` unless a persistent PNG was requested:

**Example (`review_contact_sheet`)**:

```json
{
  "filenames": ["D:/art/small.aseprite", "D:/art/medium.aseprite", "D:/art/large.aseprite"],
  "labels": ["鲸鱼 16", "末影 32", "星光 64"],
  "label_font": "<local_cjk_font_from_list_text_fonts>",
  "panel_size": 256,
  "backgrounds": ["dark", "light"],
  "save_preview_to": "D:/art/comparison.png"
}
```

## Grid edits

- Set `frame_index` once at the top level or on every map. Per-map values override the shared frame. A frame in `review` only selects the preview.
- A project palette is an ordered color list. A drawing palette maps characters to colors. Each map's palette replaces the batch palette. Keep each readback's palette with its rows. To share a palette, pass the first read's palette to the next `get_sprite_map` and use the extended result.
- `review_frame` defaults to `grid_mode="full"`. Request a small region and a specific layer for an editable grid. Copy a non-null `cel.edit` and preserve unchanged pixels in the rectangle. Its `erase_transparent=true` makes `.` clear pixels. New maps default to preserving pixels under `.`.
- For comparison, save `snapshot_id` and reuse it as `before_id` in the same session, file, frame and region with a subset of the sampled layers. Capture a fresh baseline if it expires.
- Read `data.write_status` and `data.patches[i].outside_slice` from the structured result. `get_sprite_info` reports dimensions, color mode, frames, durations, layers and tags; keep the source path separately.
- Inline `review` defaults to `grid_mode="none"`. After a committed edit, retry only `review_frame` at the suggested scale. If even 1× fails, split views or shrink the region and take a fresh baseline.

## Core request templates

Replace the absolute example path with your target project path (or a relative path only when `ASEPRITE_MCP_WORKSPACE` is configured).

Requires an existing `["base"]` cel on frame 1 (clears a 3×2 rectangle at `(4, 3)`):

**Example (`draw_sprite_maps`)**:

```json
{"filename": "D:/art/hero.aseprite", "maps": [{"layer_name": ["base"], "frame_index": 1, "x": 4, "y": 3, "rows": ["...", "..."], "palette": {}, "erase_transparent": true, "create_if_missing": false}]}
```

Requires an existing project, frame 1, and a valid session `snapshot_id` captured on the same file, frame, and region:

**Example (`review_frame`)**:

```json
{"filename": "D:/art/hero.aseprite", "frame_index": 1, "before_id": "<snapshot_id>", "preview_scale": "auto", "grid_mode": "none"}
```
