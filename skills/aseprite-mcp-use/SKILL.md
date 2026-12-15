---
name: aseprite-mcp-use
description: Author, edit, review, and export pixel art, sprites, animations, spritesheets, tilemaps, GUI panels, and game textures with the Aseprite MCP server. Trigger whenever creating or modifying .aseprite/.ase files, inspecting or importing external reference PNGs via Aseprite MCP, or delivering pixel-art, animation, or UI assets.
---

# Aseprite MCP Workflow

Author, edit, inspect, and deliver pixel art natively inside `.aseprite` projects through Aseprite MCP tools.

## Invocation Channels & Path Discipline

- **Server MCP tools (`invocation="direct"`)**: Call tools exposed directly by the `aseprite` MCP server (`create_canvas`, `get_sprite_info`, `add_layer`, `add_group`, `rename_layer`, `delete_layer`, `set_layer_visibility`, `add_frames`, `set_frame_duration_all`, `set_tag`, `get_palette`, `set_palette`, `generate_color_ramp`, `extract_palette`, `draw_sprite_maps`, `get_sprite_map`, `get_color_stats`, `import_image_as_layer`, `review_frame`, `review_contact_sheet`, `export_frame`, `export_sprite`, `export_tag`, `run_lua_script`, `search_tools`, `call_tool`).
- **Extension tools (`invocation="call_tool"`)**: Discover with `search_tools` and run via `call_tool` (`{"name": "<tool>", "arguments": {...}}`).
- **Explicit project paths**: Creating a new sprite updates the session `active_file`. When working with multiple sprites, pass `filename` to tools that default to the active project. For tools with dedicated path arguments, use those arguments, such as `filenames` on `review_contact_sheet` when comparing files.

## Branch Before Step 1

Choose project layout, entry path, and drawing mode before initializing:

1. **New sprite vs. resuming an existing `.aseprite`**:
   - **New single sprite or animation**: Initialize one canvas with `create_canvas` (`initial_layers` and `palette` when known).
   - **New multi-piece set (equipment set, icon pack, UI kit)**: Author all pieces on **one shared canvas** (e.g., `16x64` vertical or `64x16` horizontal) using `layer_groups` to isolate each piece's layers, `create_slice` to mark each region, `review_contact_sheet(slice_names=...)` to compare side-by-side, and slice export to emit separate PNGs.
   - **Resuming or editing an existing `.aseprite`**: Call `get_sprite_info` first to read the canvas dimensions, frame count, tags, and exact layer paths in `layers[].path`.
2. **Resolution tier**:
   - **`<=16x16` crisp pixel icons**: Author pixel clusters, selective colored outlines, and shading directly with `draw_sprite_maps` and `generate_color_ramp`. Keep `apply_dither_pattern` and `outline_cel` scoped to isolated masks or larger art where 4-neighbor outlines and noise patterns fit the scale.
   - **`>=32x32` sprites & panels**: Block silhouettes with `draw_geometry` (polygon or path) / `draw_ellipse_at` (equal radii for circles) or `draw_bevel_panel`, shade with `generate_color_ramp` / dither tools, and refine details locally with `draw_sprite_maps`.

## 4-Step Pipeline

1. **Step 1 — Init / Inspect**: Create and anchor a new `.aseprite` file with `create_canvas` (or `call_tool` -> `create_layered_sprite`), or inspect an existing project with `get_sprite_info`.
   - For a drawable layer, `next[].when` includes a JSON template. Fill in the actual rows and character colors before calling. `create_canvas.palette` stores an ordered color list. `draw_sprite_maps.palette` assigns characters to colors for this request. A map's own palette replaces the shared mapping in full.
   - Use `get_sprite_info` for the saved canvas dimensions and layer tree.
2. **Step 2 — Draw / Edit**: Build and store palettes (`generate_color_ramp`, `set_palette`), expand layers or timeline (`add_layer`, `add_group`, `add_frames`, `set_frame_duration_all`, `set_tag`), block geometry or UI frames, and write pixels layer-by-layer with `draw_sprite_maps`.
   - *Done when*: Target cels hold clean silhouettes, separated value groups, and bounded layers.
3. **Step 3 — Review (Sequential Gates)**: Run `review_frame` / `review_contact_sheet`. Use `before_id` with a `review_frame` snapshot to compare edits to one frame. Use `compare_frames` to compare two timeline frames. Read the contact sheet's `entries` and PNG for side-by-side review. Combine views in one call where possible to avoid redundant round-trips:
   1. **Gate 1 — Silhouette & contour**: Run `review_frame` with `layer_name="base"`, `preview_mode="layer"`, `diagnostic_views=["silhouette"]`, `show_grid=true`, and `preview_scale="auto"`. For symmetric parts, run `call_tool` -> `inspect_pixel_quality` with `checks=["symmetry"]` and `symmetry_axis`. Shade and add highlights once silhouette negative spaces, step lengths, and symmetry read cleanly.
   2. **Gate 2 — Values & 1× defects**: Run `review_frame` with `diagnostic_views=["grayscale"]`, `thumbnail_sizes=["native"]`, `preview_scale="auto"` (and temporarily hide `highlight` via `set_layer_visibility` if needed to confirm base/shade volume). *Stop rule*: Fix flat values, pillow/pancake shading, or banding by reshaping clusters—not by adding noise or heavy black outlines.
   3. **Gate 3 — Backgrounds, quality readings & edit boundaries**: Check target and contrasting `backgrounds` (e.g., `["dark", "light", "checker"]`), pass `before_id` for local edits, and run `call_tool` -> `inspect_pixel_quality` (default checks: `alpha`, `isolated`, `outline`) to catch semi-transparent fringe, edge contrast drops, or stray pixels. Keep intentional single-pixel accents (eye glints, rivets, stars).
   4. **Gate 4 — Asset-specific checks**: Run only what applies—sets/variants via `review_contact_sheet(scale=1)`, repeating tiles via `review_frame(tile_preview=true, preview_scale="auto")` + `inspect_pixel_quality(checks=["seams"])`, or animations via [Animation & Spritesheets](references/animation-and-spritesheets.md). See [Pixel Art Craft](references/pixel-art-craft.md) for diagnosis and repair rules.

   If a review reports an image-budget failure with a suggested `preview_scale`, retry only `review_frame` with that value and keep every other argument. Keep a valid `before_id`; never replay the edit that produced the image. When 1× still does not fit, split backgrounds or layers or reduce the region.
4. **Step 4 — Export**: Hide or remove scratch/reference layers (`set_layer_visibility` / `delete_layer`), then deliver via `export_frame`, `export_sprite`, `export_tag`, or `call_tool` -> `export_animation_gifs` / `export_spritesheet` / `export_layers` / `export_minecraft_texture` / `export_slices_to_minecraft`.
   - *Done when* you have confirmed the published paths in the receipt and checked the exported image dimensions.
   - Pure PNG exporters (`export_frame`, `export_spritesheet`, `export_layers`, `export_group_sprites`, `export_atlas`, `export_minecraft_texture`, `export_slices_to_minecraft`, `export_minecraft_gui_sprites`) share `png_encoding`: `default` keeps the original output, `auto` replaces it only when the lossless indexed PNG is smaller, and `indexed` requires lossless indexed output and fails without publishing when distinct RGBA entries exceed 256. The receipt `summary` reports the choice for `auto` and `indexed`.

For an existing PNG atlas, inspect the source, then discover `create_atlas_project` to initialize a single-frame project from source rectangles and exact destination layer paths. Compare the migrated regions at 1×. Verify region coverage, visible RGBA including partial transparency, transparent margins, and named slice rectangles at their destination coordinates. Apply the silhouette and value gates to regions you redraw. Use `export_atlas` to deliver an original-size PNG and its named slice UV manifest.

For a single-frame atlas with per-icon groups, discover `create_group_slices` to seed named slices from selected container children. Adjust the slices to preserve intentional margins before exporting the atlas. Use `export_group_sprites` when each PNG must isolate a child group's visible composite from overlapping artwork.

### Editing one row of an existing PNG atlas

Use this loop for a layered UI PNG where one state row changes and every other row must stay byte-for-byte equivalent. Work in a fresh temporary project until the exported result is verified.

1. Measure the canvas, row height, and replacement rectangles from the source. Read only those rectangles with `get_sprite_map(..., region=...)` or inspect them visually; do not convert a many-colour full atlas to one character grid just to verify it.
2. Initialize a new project with `create_atlas_project` using a full-canvas base layer and a separate layer for the editable mark; attach slices to the real row rectangles. A typical layout can keep the paper base, add a `Lock` layer, and preserve one slice per 19-pixel state row. Use a distinct source project name so the source PNG stays untouched; pass `overwrite=true` only after inspecting an existing destination.
3. Capture a baseline with `review_frame(grid_mode="none", preview_scale="auto")` and keep its `snapshot_id`. Read a clean paper patch and the original lock with local `get_sprite_map` calls so their RGBA can be reused without guessing from palette characters.
4. Pass the same shared palette object to `draw_sprite_maps`. Cover the old mark on the base layer with the clean paper patch, then draw the replacement on the `Lock` layer. Target only the permitted rectangles and leave unrelated layers and frames alone.
5. Review with the saved `before_id` without grids, and read only the reviewed region for a final local check. `changes.composite.changed_bounds` is useful for finding whether a patch escaped its intended rectangle; full-image acceptance still compares exported RGBA, not a quantized character map. The preview `region` can be passed unchanged to `get_sprite_map`.
6. Export with `export_frame(scale=1)`. Keep the `Lock` layer editable and confirm the exported image matches the source outside the permitted rectangles.

## Layer Stack, Palettes, Patching & External Images

### Semantic Layer Stack & Management

- Order layers bottom-to-top by visual role: `base` -> `shade` -> `highlight` -> `accents` / `outline`.
- **Occlusion boundary**: Place `outline` **below** `accents` when decorative accessories protrude past the main silhouette; place `outline` **above** `highlight` when accessories sit strictly inside the contour.
- **Per-piece group isolation**: Pass `layer_groups` to `create_canvas` (or expand later with `add_group` and `add_layer`) so `outline_cel`, `drop_shadow`, and color adjustments stay isolated to paths such as `["helmet", "base"]`.
- **Housekeeping & isolation**: Use `rename_layer` to keep semantic roles clear, `set_layer_visibility` to isolate base/shade layers during review or hide guide overlays, and `delete_layer` to remove scratch layers before export.

### Shading Ramps, Stored Palettes & GUI Panels

- `generate_color_ramp` defaults to `tone_mode="cool_shadow"` and `preserve_endpoint_contrast=True`, shifting shadows toward cool hues and keeping pale endpoints from collapsing into repeated `#FFFFFF` or `#000000`. Switch to `tone_mode="warm_shadow"` or `tone_mode="linear"` when warm shadows or fixed linear hue offsets are desired.
- Use `set_palette` to store a planned palette (such as one from `generate_color_ramp`), or pass `sync_palette=true` on `draw_sprite_maps` to store the colors used by that batch. `extract_palette` stores the extracted palette when run on a native project. `quantize_to_palette` uses the sprite's stored palette.
- For pixel UI panels and slots, call `call_tool` -> `draw_bevel_panel` (`preset`: `"custom"`, `"mc_slot"`, `"mc_panel"`, `"mc_button"`), or define a template slice with `create_slice` + `set_slice_center` and render arbitrary sizes via `call_tool` -> `draw_nine_slice_panel`. For Minecraft GUI delivery, use `export_minecraft_gui_sprites` to write each sprite with its scaling metadata.

### Localized Patching & Diff Review (Primary Iteration Loop)

1. Run `review_frame` with `frame_index=1`, `preview_mode="both"`, and either `layer_name="base"` for one cel or `layer_names=[["base"], ["detail"]]` for several. Save `snapshot_id` for the diff.
2. Reuse `cel.edit` from a single-layer review or `cels[].edit` from a multi-layer review. For a local patch, set `x`, `y`, and `rows` to the edit rectangle. Set `erase_transparent=true` to clear transparent cells inside it and `create_if_missing=false` to require an existing cel.
3. Pass a modified copy as `draw_sprite_maps(filename=..., maps=[cel.edit])`. Each map needs its own palette or a shared top-level `palette`. Combine edits to several layers or frames in the same `maps` array.
4. For inline review, reuse the suggested `review` object with the actual `frame_index`, `before_id`, `region` and `layer_name` or `layer_names`. One call reviews one frame. Use `review_contact_sheet(frame_indices=...)` for the sequence.

To clear a rectangle on an existing cel, use the erase request below. The empty mapping is intentional. Dots leave pixels in place by default. With `erase_transparent=true` each dot clears one pixel. For a replacement in the same commit, put the erase map before the new drawing.

Read `data.write_status` for the batch and `patches[].status`, `changed_pixels` and `changed_bounds` for each step. On commit, `data.layer_paths` includes targets changed along the way, even if another patch restored them. An unchanged batch returns an empty list. Use `get_sprite_info` for the project tree. A successful explicit `draw_sprite_maps` selects that file even when unchanged or when its inline preview fails. Pass `filename` on every multi-project request.

### Sharing one palette between geometry and grids

Keep one colour map and pass its values to both channels. Geometry takes concrete colour strings, while character grids take the map itself:

- Define `palette = {"P": "#EBD8AF", "I": "#3B2A1F", "L": "#C9A45C"}`.
- Call `call_tool("draw_geometry", {"filename": ..., "frame_index": 1, "operations": [{"kind": "polygon", "layer_name": "Paper", "points": [...], "fill": true, "color": palette["P"]}, {"kind": "path", "layer_name": "Paper", "points": [...], "color": palette["I"]}]})` for large shapes and contours.
- Call `draw_sprite_maps(filename=..., palette=palette, maps=[{"layer_name": "Details", "frame_index": 1, "x": ..., "y": ..., "rows": [".IL.", "ILL."]}])` for small marks. Reset or reuse the same palette on later patches so colour assignments stay stable.

### External Reference Images & Draft Import

- **Read-only reference inspection**: Pass `.png`, `.bmp`, or `.webp` paths to `review_frame`, `get_sprite_map`, `get_color_stats`, `extract_palette`, `review_contact_sheet`, or `call_tool` -> `inspect_pixel_quality` without changing `active_file`.
- **Import reference or draft onto a layer**: Use `import_image_as_layer` to place a single-frame 8-bit PNG, BMP, or WebP into an RGB project, with optional preprocessing (`target_width` + `target_height` for nearest-neighbor resize, `chroma_key` + `chroma_tolerance` for background removal, `alpha_threshold` + `preserve_alpha` for crisp edges, `remove_isolated=true`). Check `write_status`, `outcome`, the target origin, the overlap rectangle, and its source/target visible counts before relying on the result; `outcome="unchanged"` means nothing was published. Trace or refine onto native layers, then hide (`set_layer_visibility`) or remove (`delete_layer`) the reference layer before export.

## Minimal Payload Reference

| Step | Tool | Payload |
| --- | --- | --- |
| 1 | `create_canvas` | `{"width": 16, "height": 16, "filename": "D:/art/hero.aseprite", "initial_layers": ["base", "shade", "highlight", "outline"], "palette": ["#1E1428", "#6DC2CA"]}` |
| 1 (resume) | `get_sprite_info` | `{"filename": "D:/art/hero.aseprite"}` |
| 2 | `draw_sprite_maps` | `{"filename": "D:/art/hero.aseprite", "palette": {"A": "#8B5A2B", "B": "#F2C48D"}, "sync_palette": true, "maps": [{"layer_name": "base", "frame_index": 1, "x": 0, "y": 0, "rows": [".AA.", "AAAA"]}]}` |
| 2 (patch) | `draw_sprite_maps` | `{"filename": "D:/art/hero.aseprite", "maps": [{"layer_name": "base", "frame_index": 1, "x": 1, "y": 0, "rows": ["B."], "palette": {"B": "#F2C48D"}, "erase_transparent": true, "create_if_missing": false}]}` |
| 2 (erase 3×2) | `draw_sprite_maps` | `{"filename":"D:/art/hero.aseprite","maps":[{"layer_name":["base"],"frame_index":1,"x":4,"y":3,"rows":["...","..."],"palette":{},"erase_transparent":true,"create_if_missing":false}]}` |
| 3 (diag) | `review_frame` | `{"filename": "D:/art/hero.aseprite", "frame_index": 1, "backgrounds": ["dark", "light", "checker"], "diagnostic_views": ["silhouette", "grayscale"], "thumbnail_sizes": ["native"], "preview_scale": "auto", "grid_mode": "none"}` |
| 3 (diff) | `review_frame` | `{"filename": "D:/art/hero.aseprite", "frame_index": 1, "before_id": "<snapshot_id>", "grid_mode": "none"}` |
| 3 (QA) | `call_tool` (`inspect_pixel_quality`) | `{"name": "inspect_pixel_quality", "arguments": {"filename": "D:/art/hero.aseprite", "frame_index": 1, "checks": ["alpha", "isolated", "outline"]}}` |
| 4 | `export_frame` | `{"filename": "D:/art/hero.aseprite", "frame_index": 1, "output_filename": "D:/art/hero.png", "scale": 1}` |

## Scenario Routing

| Scenario | Channel | Tool |
| --- | --- | --- |
| Inspect canvas size, layer paths, frame count, and tags | MCP | `get_sprite_info` |
| Manage layers, groups, renaming, deletion, and visibility | MCP | `add_layer` / `add_group` / `rename_layer` / `delete_layer` / `set_layer_visibility` |
| Build animation frames, uniform timing, and loop tags | MCP | `add_frames` / `set_frame_duration_all` / `set_tag` |
| Append one frame | MCP | `add_frames(count=1)` |
| Set timing on selected frames | `call_tool` | `set_frame_durations(frames=[{"frame_index": 8, "duration_ms": 150}])` |
| Inspect, extract, or lock sprite palettes and color counts | MCP | `get_palette` / `set_palette` / `extract_palette` / `get_color_stats` |
| Generate shading color ramps (cool/warm shadow or linear) | MCP | `generate_color_ramp` |
| Import external draft/reference PNG with optional resize or chroma-key | MCP | `import_image_as_layer` |
| Compare sprites, frames, slices, or PNG references side-by-side | MCP | `review_contact_sheet` |
| Measure alpha, isolated pixels, exterior edges, seams, and symmetry | `call_tool` | `inspect_pixel_quality` |
| Recolor by luminance rank or clean isolated pixels on a cel | `call_tool` | `recolor_by_luminance` / `clean_isolated_pixels` |
| Copy layers across `.aseprite` files | `call_tool` | `copy_layers_between_sprites` |
| 1px outlines & clipped drop shadows | `call_tool` | `outline_native` / `outline_cel` / `drop_shadow` |
| HSL, brightness/contrast, blur/sharpen/emboss | `call_tool` | `adjust_hsl_native` / `adjust_brightness_contrast` / `apply_convolution` |
| Bayer dither fills, accents & gradients | `call_tool` | `draw_dither_detail` / `apply_dither_pattern` / `apply_dither_gradient` |
| Beveled UI panels, slots & 9-slice rendering | `call_tool` | `draw_bevel_panel` / `draw_nine_slice_panel` |
| Slice bounds, 9-patch metadata, spritesheets & split layers | `call_tool` | `create_slice` / `set_slice_center` / `export_spritesheet` / `export_layers` |
| Eased animation tweening, onion skin, frame diff & QA | `call_tool` | `tween_cel_positions_eased` / `oscillate_cel_positions` / `render_onion_skin` / `compare_frames` / `validate_scene` / `audit_animation` / `animation_sanitize` |
| Bitmap/TTF pixel text, tilemaps & local HTTP preview | `call_tool` | `draw_text` / `create_tilemap_layer` / `start_preview_server` |

## Extension Discovery & Lua Escape Hatch

- Start with [Drawing recipes](references/drawing-recipes.md) for polygons, paths, ellipses, individual pixels, dither gradients and native outlines. Look up the full input contract for options outside a recipe.
- Search by English or Chinese intent with `search_tools`. The default `brief` view shows effects, required inputs and choices. Use `distinction` to resolve ambiguous matches. Refine a fallback query before calling a tool.
- Fetch one input contract with `search_tools(query="<exact name>", detail="call", limit=1)`. Use `detail="full"` for the output schema or additional examples. Supply real task values for every `missing_args` entry in a proposed `next` step.
- Read `effect_note` for conditional writes. Use `animation_sanitize(report_only=true)` to inspect without saving. For raw cel pixels use `get_pixel_color` or `get_pixels_rect`. For the visible composite use `get_composite_pixel` or `get_composite_rect`.
- Use `run_lua_script` only when no dedicated MCP or `call_tool` tool fits (Lua 5.4: `x^y`, `math.atan(y, x)`; populate `Image` before `spr:newCel` or offset sprite coordinates by `cel.position`; pass `auto_save=True` for atomic staged saves).

## Specialized References

- **Contact sheets**. Use `scale="auto"` for the largest shared integer scale or `panel_size=256` for equal display areas. Pass the original projects in `filenames`. See [Contact sheets](references/pixel-art-craft.md#contact-sheets) for Chinese titles and per-item scales.
- **Pixel art craft, quality readings & variants**: Read [Pixel Art Craft](references/pixel-art-craft.md) before authoring new pixel art, diagnosing 1× defects, interpreting `inspect_pixel_quality` metrics, checking repeating tiles, or creating asset variants.
- **Animation timelines, motion checks & spritesheets**: Read [Animation & Spritesheets](references/animation-and-spritesheets.md) when creating multi-frame animations, applying eased tweens or oscillations, auditing loops with onion skin / `compare_frames` / `audit_animation`, or exporting GIFs, tags, and spritesheets.
- **Minecraft Java Edition textures, item/armor sets & GUI**: Read [Minecraft Textures](references/minecraft-textures.md) when authoring MC item/block textures, resolving 16x16 item icons vs. 64x32 worn armor (`layer_1`/`layer_2`), building single-canvas sliced sets, animating `.png.mcmeta` strips, or creating/checking MC HUD/slot GUI assets. Java Edition **1.20.2** introduced individual vanilla GUI sprites under `textures/gui/sprites` and `gui.scaling` metadata for nine-slice scaling. [Vanilla GUI Sprite Delivery](references/minecraft-textures.md#vanilla-gui-sprite-delivery-java-edition-1202)
