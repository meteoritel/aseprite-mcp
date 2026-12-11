---
name: aseprite-mcp-use
description: Author, edit, review, and export pixel art, sprites, animations, spritesheets, tilemaps, GUI panels, and game textures with the Aseprite MCP server. Trigger whenever creating or modifying .aseprite/.ase files, inspecting external reference PNGs via Aseprite MCP, or delivering pixel-art or UI assets.
---

# Aseprite MCP Workflow

Author, edit, inspect, and deliver pixel art natively inside `.aseprite` projects through Aseprite MCP tools.

## Invocation Channels & Path Discipline

- **Server MCP tools (`invocation="direct"`)**: Call tools exposed by the `aseprite` MCP server (`create_canvas`, `generate_color_ramp`, `draw_sprite_maps`, `review_frame`, `export_frame`, `search_tools`, `call_tool`, etc.) through your host's MCP tool caller (directly if registered flat, or through the host's MCP dispatcher when MCP tools are lazy-loaded).
- **Extension tools (`invocation="call_tool"`)**: Discover with `search_tools` and run via the `call_tool` MCP tool (`{"name": "<tool>", "arguments": {...}}`).
- **Explicit `filename`**: Creating a new sprite updates the session `active_file`. Pass explicit `filename` on every call whenever a session touches more than one sprite.

## Branch Before Step 1

Choose project layout and drawing mode from the task shape before initializing:

1. **Single sprite vs. multi-piece set**:
   - **Single item or character**: Initialize one canvas with `initial_layers`.
   - **Multi-piece set (equipment set, icon pack, UI kit)**: Author all pieces on **one shared canvas** (e.g., `16x64` vertical or `64x16` horizontal) using `layer_groups` to isolate each piece's layers, `create_slice` to mark each region, `review_contact_sheet(slice_names=...)` to compare side-by-side, and slice export to emit separate PNGs.
2. **Resolution tier**:
   - **`<=16x16` crisp pixel icons**: Author pixel clusters, selective colored outlines, and shading directly with `draw_sprite_maps` and `generate_color_ramp`. Keep `apply_dither_pattern` and `outline_cel` scoped to isolated masks or larger art where 4-neighbor outlines and noise patterns fit the scale.
   - **`>=32x32` sprites & panels**: Block silhouettes with `draw_geometry` / `draw_polygon` / `draw_ellipse_at` or `draw_bevel_panel`, shade with `generate_color_ramp` / dither tools, and refine details locally with `draw_sprite_map`.

## 4-Step Pipeline

1. **Step 1 — Init**: Initialize and anchor the `.aseprite` file with `create_canvas` (`initial_layers`, `layer_groups`, and `palette` when known) or `call_tool` -> `create_layered_sprite`.
   - *Done when*: Receipt returns the exact `filename` and expected `layer_paths`.
2. **Step 2 — Draw / Edit**: Build shading ramps (`generate_color_ramp`), block geometry or UI frames, and write pixels layer-by-layer (`draw_sprite_maps` / `draw_sprite_map`).
   - *Done when*: All target cels hold clean silhouettes, separated values, and bounded layers.
3. **Step 3 — Review**: Render inline PNGs across contrast backgrounds (`review_frame` / `review_contact_sheet`) and track `snapshot_id` via `before_id`.
   1. **Silhouette and contour**. In `review_frame`, inspect the shape at its intended size and use the grid to locate unintended bumps, gaps, or uneven steps. Fix the base cel or geometry before refining the shading.
   2. **Values and 1× defects**. Check that the main lit and shadow shapes read at native size. If volume or edges flatten, revise the affected clusters and check the value transitions again.
   3. **Backgrounds and edit boundaries**. Check the intended background and a contrasting one. Match the baseline region and cels when passing `before_id`. Repair edges that merge into the background and restore pixels outside the requested edit.
   4. **Asset-specific checks**. Check set alignment, repeating surfaces, or animation when the asset uses them. Repair the affected layer, edge, or frame and repeat the checks that change touches. [Pixel Art Craft](references/pixel-art-craft.md)
4. **Step 4 — Export**: Deliver PNGs, strips, spritesheets, or slices (`export_frame`, `export_sprite`, `export_tag`, or `call_tool` -> `export_spritesheet` / `export_layers` / `export_minecraft_texture` / `export_slices_to_minecraft`).
   - *Done when*: Published file paths and expected pixel dimensions are confirmed in the receipt.

## Layer Stack, Shading & Localized Patching

### Semantic Layer Stack & Isolation

- Order layers bottom-to-top by visual role: `base` -> `shade` -> `highlight` -> `accents` / `outline`.
- **Occlusion boundary**: Place `outline` **below** `accents` when decorative accessories protrude past the main silhouette; place `outline` **above** `highlight` when accessories sit strictly inside the contour.
- **Per-piece group isolation**: In `create_canvas`, pass `layer_groups` (e.g., `[{"name": "helmet", "layers": ["base", "shade", "highlight", "accents", "outline"]}]`) so `outline_cel`, `drop_shadow`, and color adjustments stay isolated to `["helmet", "base"]` without bleeding into adjacent slices.

### Shading Ramps & GUI Panels

- `generate_color_ramp` defaults to `tone_mode="cool_shadow"` and `preserve_endpoint_contrast=True`, shifting shadows toward cool hues and protecting light/dark endpoints from collapsing into repeated `#FFFFFF` or `#000000` values (safe for pale fur or pastel creams such as `#F4E6D6`). Switch to `tone_mode="warm_shadow"` or `tone_mode="linear"` when warm shadows or fixed linear hue offsets are desired.
- For pixel UI panels and slots, call `call_tool` -> `draw_bevel_panel` (`preset`: `"custom"`, `"mc_slot"`, `"mc_panel"`, `"mc_button"`), or define a template slice with `create_slice` + `set_slice_center` and render arbitrary panel sizes via `call_tool` -> `draw_nine_slice_panel`.

### Localized Patching & Diff Review (Primary Iteration Loop)

1. Run `review_frame` (`frame_index=1, layer_names=[["base"], ["detail"]], preview_mode="both"`) to inspect composite + raw cels and save `snapshot_id`.
2. Copy `cel.edit` or target a tight sub-rectangle (`x`, `y`, `rows`, `erase_transparent=true`, `create_if_missing=false`) via `draw_sprite_map` / `draw_sprite_maps` instead of rewriting full canvases.
3. Combine edit + visual verification in one round-trip with `review={"frame_index": 1, "before_id": "<snapshot_id>", "grid_mode": "none"}` (`EditReview` also supports `show_grid`, `preview_mode`, `layer_name`, `layer_names`, `palette`, `backgrounds`, and `save_preview_to`).

### External Reference Images (Read-Only)

Pass `.png`, `.bmp`, or `.webp` paths to `review_frame`, `get_sprite_map`, `get_color_stats`, `extract_palette`, or `review_contact_sheet` to inspect references read-only without changing `active_file`.

## Minimal Payload Reference

| Step | Tool | Payload |
| --- | --- | --- |
| 1 | `create_canvas` | `{"width": 16, "height": 16, "filename": "D:/art/hero.aseprite", "initial_layers": ["base", "shade", "highlight", "outline"], "palette": ["#1E1428", "#6DC2CA"]}` |
| 1 (set) | `create_canvas` | `{"width": 16, "height": 64, "filename": "D:/art/set.aseprite", "layer_groups": [{"name": "item_a", "layers": ["base", "shade", "outline"]}, {"name": "item_b", "layers": ["base", "shade", "outline"]}]}` |
| 2 | `draw_sprite_maps` | `{"filename": "D:/art/hero.aseprite", "palette": {"A": "#8B5A2B", "B": "#F2C48D"}, "sync_palette": true, "maps": [{"layer_name": "base", "frame_index": 1, "x": 0, "y": 0, "rows": [".AA.", "AAAA"]}]}` |
| 2 (patch) | `draw_sprite_map` | `{"filename": "D:/art/hero.aseprite", "layer_name": "highlight", "frame_index": 1, "x": 4, "y": 4, "rows": ["B."], "palette": {"B": "#F2C48D"}, "erase_transparent": true, "create_if_missing": false}` |
| 3 | `review_frame` | `{"filename": "D:/art/hero.aseprite", "frame_index": 1, "backgrounds": ["dark", "light", "checker"], "preview_scale": "auto", "grid_mode": "none"}` |
| 3 (diff) | `review_frame` | `{"filename": "D:/art/hero.aseprite", "frame_index": 1, "before_id": "<snapshot_id>", "grid_mode": "none"}` |
| 4 | `export_frame` | `{"filename": "D:/art/hero.aseprite", "frame_index": 1, "output_filename": "D:/art/hero.png", "scale": 1}` |

## Scenario Routing

| Scenario | Channel | Tool |
| --- | --- | --- |
| Compare sprites, frames, slices, or PNG references side-by-side | MCP | `review_contact_sheet` |
| Inspect used colors vs. stored palette | MCP | `get_color_stats` / `get_palette` |
| Measure alpha, isolated colors, exterior edges, seams, and symmetry | `call_tool` | `inspect_pixel_quality` |
| Generate shading color ramps (cool/warm shadow or linear) | MCP | `generate_color_ramp` |
| Recolor a material layer or clean isolated pixels in a selected cel | `call_tool` | `recolor_by_luminance` / `clean_isolated_pixels` |
| Copy layers across `.aseprite` files | `call_tool` | `copy_layers_between_sprites` |
| 1px outlines & clipped drop shadows | `call_tool` | `outline_native` / `outline_cel` / `drop_shadow` |
| HSL, brightness/contrast, blur/sharpen/emboss | `call_tool` | `adjust_hsl_native` / `adjust_brightness_contrast` / `apply_convolution` |
| Bayer dither fills, accents & gradients | `call_tool` | `draw_dither_detail` / `apply_dither_pattern` / `apply_dither_gradient` |
| Beveled UI panels, slots & 9-slice rendering | `call_tool` | `draw_bevel_panel` / `draw_nine_slice_panel` |
| Slice bounds, 9-patch metadata, spritesheets & split layers | `call_tool` | `create_slice` / `set_slice_center` / `export_spritesheet` / `export_layers` |
| Eased animation tweening, oscillation & QA | `call_tool` | `tween_cel_positions_eased` / `oscillate_cel_positions` / `validate_scene` / `audit_animation` / `animation_sanitize` |
| Bitmap/TTF pixel text, tilemaps & local HTTP preview | `call_tool` | `draw_text` / `create_tilemap_layer` / `start_preview_server` |

## Extension Discovery & Lua Escape Hatch

- Search capabilities first with `search_tools` (`{"query": "<intent>", "detail": "brief"}`, supports English/Chinese keywords and `category` filtering), then fetch schema and examples with `search_tools` (`{"query": "<tool_name>", "detail": "full", "limit": 1}`).
- Use `run_lua_script` only when no dedicated MCP or `call_tool` tool fits (Lua 5.4: `x^y`, `math.atan(y, x)`; populate `Image` before `spr:newCel` or offset sprite coordinates by `cel.position`; pass `auto_save=True` for atomic staged saves).

## Specialized References

- **Pixel art craft**. Use the review examples when diagnosing 1× defects, aligning variants, or checking repeat and animation continuity. [Pixel Art Craft](references/pixel-art-craft.md)
- **Minecraft Java Edition textures, item/armor sets & GUI**: Read [`references/minecraft-textures.md`](references/minecraft-textures.md) when authoring MC item/block textures, resolving 16x16 item icons vs. 64x32 worn armor (`layer_1`/`layer_2`), building single-canvas sliced sets, animating `.png.mcmeta` strips, or creating/checking MC HUD/slot GUI assets.
