---
name: aseprite-mcp-use
description: Author, edit, review, and export pixel art, sprites, animations, spritesheets, tilemaps, and game textures with the Aseprite MCP server. Trigger whenever creating or modifying .aseprite/.ase files, inspecting external reference PNGs via Aseprite MCP, or delivering pixel-art assets.
---

# Aseprite MCP Workflow

Author, edit, inspect, and deliver pixel art directly inside native `.aseprite` projects through Aseprite MCP tools.

## Core Discipline

- **Call MCP tools immediately.** Never pre-compute full-canvas ASCII pixel grids in reasoning/prose or fall back to local Python/Pillow scripts before calling MCP tools.
- **Follow the 4-step pipeline (`Step 1` -> `Step 2` -> `Step 3` -> `Step 4`):**
  1. **Step 1 — Init**: Call `create_canvas` (with `initial_layers` and `palette` when known) or `call_tool("create_layered_sprite", ...)` to create and anchor the project.
  2. **Step 2 — Draw / Edit**: Use geometry (`draw_polygon`, `draw_path`, `draw_geometry`, `draw_rectangle_at`, `draw_ellipse_at`), dither (`draw_dither_detail`, `apply_dither_pattern`, `apply_dither_gradient`), and `draw_sprite_maps` / `draw_sprite_map` to build layers cleanly.
  3. **Step 3 — Review**: Call `review_frame` to visually verify inline PNGs across backgrounds, check `snapshot_id` diffs with `before_id`, and read editable cel grids when targeting localized fixes.
  4. **Step 4 — Export**: Call `export_frame`, `export_sprite`, `export_tag`, or extension exporters (`export_spritesheet`, `export_layers`).
- **Act on `next` and corrective errors.** Every tool response provides a `next` field with concrete follow-up calls; out-of-order calls return the missing prerequisite and target step.
- **Keep paths explicit when parallel.** Omit `filename` only in sequential single-file edits; pass explicit `filename` on every call when editing multiple sprites concurrently.

## Minimal Cheat Sheet

Skip reading nested `$defs` for routine calls by starting from these minimal shapes:

| Step | Tool | Minimal Payload |
| --- | --- | --- |
| 1 | `create_canvas` | `{"width": 16, "height": 16, "filename": "D:/art/hero.aseprite", "initial_layers": ["base", "detail"], "palette": ["#1E1428", "#6DC2CA"]}` |
| 1 (alt) | `call_tool` (`create_layered_sprite`) | `{"name": "create_layered_sprite", "arguments": {"filename": "D:/art/coin.aseprite", "rows": [".SS.", "SBB."], "palette": {"B": "#8B5A2B", "S": "#F2C48D"}, "layers": [{"name": "base", "mapping": {"B": "B", "S": "B"}}, {"name": "shine", "mapping": {"S": "S"}}]}}` |
| 2 | `draw_sprite_maps` | `{"palette": {"A": "#8B5A2B", "B": "#F2C48D"}, "sync_palette": true, "maps": [{"layer_name": "base", "frame_index": 1, "x": 0, "y": 0, "rows": [".AA.", "AAAA"]}]}` |
| 2 (local) | `draw_sprite_map` | `{"layer_name": "detail", "frame_index": 1, "x": 4, "y": 4, "rows": ["B."], "palette": {"B": "#F2C48D"}, "erase_transparent": true, "create_if_missing": false}` |
| 3 | `review_frame` | `{"frame_index": 1, "backgrounds": ["dark", "light", "checker"], "preview_scale": "auto", "grid_mode": "none"}` |
| 3 (diff) | `review_frame` | `{"frame_index": 1, "before_id": "<snapshot_id>", "grid_mode": "none"}` |
| 4 | `export_frame` | `{"frame_index": 1, "output_filename": "D:/art/hero.png", "scale": 1}` |

## Authoring & Iteration Workflows

### Larger Canvases (32x32 and above)

1. Block out silhouettes and shapes with `draw_polygon`, `draw_path`, `draw_rectangle_at`, `draw_ellipse_at`, or batch extension `draw_geometry`.
2. Add shading, highlights, and texture using `generate_color_ramp`, `draw_dither_detail`, `apply_dither_pattern`, or `apply_dither_gradient`.
3. Refine localized pixels using `draw_sprite_maps` with per-map `x`, `y` offsets and inspect with `review_frame(region={"x": ..., "y": ..., "width": ..., "height": ...})`.
4. To review and save in one round-trip, pass `review={"frame_index": 1, "before_id": "<snapshot_id>"}` to `draw_sprite_maps`. If `review.error` is returned, check `write_status` and call `review_frame` separately.

### Targeted Cel Edits & Diff Review

1. Run `review_frame(frame_index=1, layer_names=[["base"], ["detail"]], preview_mode="both")` to inspect both the composite and raw cels, saving `snapshot_id`.
2. Copy `cel.edit` from the response, modify `rows` / `palette`, and submit via `draw_sprite_map` or `draw_sprite_maps`. Remember `erase_transparent=true` clears `.` cells inside that rectangle while `erase_transparent=false` leaves existing pixels untouched.
3. Re-run `review_frame(frame_index=1, before_id="<snapshot_id>")` to verify `changes.composite` and `changes.cels` (subsets and reordered `layer_names` are supported).

### External Reference Images (Read-Only)

Pass `.png`, `.bmp`, or `.webp` paths directly to `review_frame`, `get_sprite_map`, `get_color_stats`, `extract_palette`, or `review_contact_sheet`. These run read-only without modifying the active `.aseprite` project.

## Scenario Routing

| Scenario | Invocation | Tool |
| --- | --- | --- |
| Compare multiple sprites, frames, slices, or reference PNGs side by side | Direct | `review_contact_sheet` |
| Inspect actual visible colors vs saved palette | Direct | `get_color_stats` / `get_palette` |
| Generate hue-shifted shading color ramps | Direct | `generate_color_ramp` |
| Copy layers across `.aseprite` files | `call_tool` | `copy_layers_between_sprites` |
| 1px outlines & clipped drop shadows | `call_tool` | `outline_native` / `outline_cel` / `drop_shadow` |
| HSL, brightness/contrast, blur/sharpen/emboss | `call_tool` | `adjust_hsl_native` / `adjust_brightness_contrast` / `apply_convolution` |
| Bayer dither fills, accents & gradients | Direct / `call_tool` | `draw_dither_detail` / `apply_dither_pattern` / `apply_dither_gradient` |
| Spritesheets, split layers, 9-slice regions | `call_tool` | `export_spritesheet` / `export_layers` / `create_slice` |
| Eased animation tweening, oscillation & QA | `call_tool` | `tween_cel_positions_eased` / `oscillate_cel_positions` / `validate_scene` / `audit_animation` / `animation_sanitize` |
| Bitmap/TTF pixel text, tilemaps & local HTTP preview | `call_tool` | `draw_text` / `create_tilemap_layer` / `start_preview_server` |

## Extension Discovery & Lua Escape Hatch

- Search capabilities first with `search_tools(query="<intent>", detail="brief")` (supports English and Chinese keywords plus `category` filtering), then fetch the full schema and verified examples via `search_tools(query="<tool_name>", detail="full", limit=1)`.
- Execute `invocation="direct"` tools directly and `invocation="call_tool"` extensions via `call_tool(name="<tool_name>", arguments={...})`.
- Use `run_lua_script` only when no dedicated core or extension tool fits:
  - Aseprite uses Lua 5.4 (`x^y`, `math.atan(y, x)`).
  - Populate an `Image` before passing to `spr:newCel`, or draw onto the returned `cel.image` (offsetting sprite coordinates by `cel.position`).
  - Pass `auto_save=True` for atomic staged saves, or call `spr:saveAs(spr.filename)` manually.

## Specialized References

- **Minecraft Java Edition textures & resource packs**: Read [`references/minecraft-textures.md`](references/minecraft-textures.md) when authoring MC blocks, items, animated `.png.mcmeta` strips, HUD/slot preview checks, or sliced item sets.
