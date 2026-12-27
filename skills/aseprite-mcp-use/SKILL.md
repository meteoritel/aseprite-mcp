---
name: aseprite-mcp-use
description: Author, edit, inspect, and export pixel art, animations, spritesheets, GIFs, UI atlases, and contact sheets with Aseprite MCP. Use for Minecraft pixel art, static Java block JSON modeling, face UV mapping, texture packs, plants, items and GUI sprites. Also covers .aseprite/.ase edits and read-only raster references. Excludes general image conversion and server development.
---

# Aseprite MCP Workflow

## Choose a task

| Goal | Start here |
| --- | --- |
| Create a sprite, icon or set | `create_canvas` with known layers and palette → `draw_sprite_maps` → `review_frame` → `export_frame`. See [drawing recipes](references/drawing-recipes.md) and [pixel art craft](references/pixel-art-craft.md). |
| Patch an existing project | `get_sprite_info` → review the exact layer and region → edit a copy of `cel.edit` → compare with `before_id`. |
| Migrate or edit a PNG atlas | [Atlas and UI migration](references/atlas-and-ui-migration.md) |
| Compare assets | `review_contact_sheet` with one of `filenames`, `frame_indices` or `slice_names`. See [contact sheets](references/pixel-art-craft.md#contact-sheets). |
| Merge projects, copy frames or animate | [Animation and spritesheets](references/animation-and-spritesheets.md) |
| Update PNGs from frames, slices or block slots | [Static textures](references/static-textures.md) |
| Draw or critique any Minecraft asset | [Minecraft pixel art](references/minecraft-pixel-art.md) for shared style, materials and use-specific checks. For a format-only operation go straight to its reference below. |
| Design a static Java block, map UVs, texture glass or inspect existing model JSON | [Static block models and UVs](references/minecraft-models.md) |
| Create an opaque full cube, review tiled walls or deliver plant growth stages | [Minecraft blocks and plants](references/minecraft-blocks.md) |
| Make Minecraft items, armor, GUI sprites or animated strips | [Minecraft textures](references/minecraft-textures.md) |

## Tool calls

Search by intent with `search_tools`. For `ambiguous` or `fallback` results, compare `distinction` and `effect`. Fetch inputs with `search_tools(query="<exact name>", detail="call", limit=1)`. Use `detail="full"` for output schemas. Call direct tools by name and extensions through `call_tool(name=..., arguments=...)`. Check for a dedicated tool before using `run_lua_script`.

Use absolute paths unless `ASEPRITE_MCP_WORKSPACE` is set. Pass explicit paths for multiple projects or parallel calls. Follow `next` after filling `missing_args` with real content.

## Coordinates and slices

Frames start at 1. Use exact `layers[].path` arrays and reuse `region` objects with `x`, `y`, `width` and `height`. Omit `region` to filter a whole cel.

`create_slice` preserves fixed padding. `create_group_slices` uses visible bounds. Set `maps[].slice_name` in `draw_sprite_maps` or `slice_name` in `draw_geometry`, `outline_cel` and `drop_shadow` for local coordinates and clipping. Check `outside_slice`. Other drawing tools use canvas coordinates.

## Read-only review

Use `review_frame` for the visible composite or `preview_mode="layer"` for raw cels. To change visibility for subset comparisons, work on a `copy_sprite` copy. Use `preview_scale="auto"` or 1–8 for frame and inline previews. Contact sheet `scale` accepts `"auto"` or 1–16. Use `save_preview_to` for persistent output.

- `get_palette` reads stored colors. `get_color_stats` counts visible colors. `extract_palette` replaces a native project's stored palette.
- External PNG, BMP and WebP images open read-only on frame 1. Use `import_image_as_layer` to bring a raster into an RGB project.
- For inspection with `animation_sanitize`, set `report_only=true`.

## Grid edits

- A project palette is an ordered color list. A drawing palette maps characters to colors. Each map's palette replaces the batch palette. Keep each readback's palette with its rows. To share a palette, pass the first read's palette to the next `get_sprite_map` and use the extended result.
- `review_frame` defaults to `grid_mode="full"`. Request a small region and a specific layer for an editable grid. Copy a non-null `cel.edit` and preserve unchanged pixels in the rectangle. Its `erase_transparent=true` makes `.` clear pixels. New maps default to preserving pixels under `.`.
- For comparison, save `snapshot_id` and reuse it as `before_id` in the same session, file, frame and region with a subset of the sampled layers. Capture a fresh baseline if it expires.
- Inline `review` defaults to `grid_mode="none"`. Check `write_status` and `patches`. After a committed edit with a preview error, retry only `review_frame` with the suggested scale.

## PNG encoding

For exporters with `png_encoding`, `"default"` keeps the generated PNG. `"auto"` uses indexed output when smaller. `"indexed"` requires at most 256 distinct RGBA entries per image. Indexed output combines fully transparent pixels into transparent black.

## Core request templates

Replace the absolute example path with your target project path (or a relative path only when `ASEPRITE_MCP_WORKSPACE` is configured).

Requires an existing `.aseprite` project with frame 1 (creates top-level `"base"` if missing):

**Example (`draw_sprite_maps`)**:

```json
{"filename": "D:/art/hero.aseprite", "palette": {"A": "#8B5A2B", "B": "#F2C48D"}, "sync_palette": true, "maps": [{"layer_name": "base", "frame_index": 1, "x": 0, "y": 0, "rows": [".AA.", "ABBA"]}]}
```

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
