---
name: aseprite-mcp-use
description: Author, edit, inspect, and export pixel art, animations, spritesheets, GIFs, UI atlases, contact sheets, and Minecraft textures, GUI sprites, 3D blocks, and plants/crops via the Aseprite MCP server. Use for .aseprite/.ase projects, localized pixel patches, and Aseprite-based inspection of reference PNG/BMP/WebP files. Scope to Aseprite MCP pixel-art workflows rather than general image conversion or developing this server.
---

# Aseprite MCP Workflow

Decision entry for authoring, patching, inspecting, and exporting pixel art natively through Aseprite MCP tools. Rely on `tools/list` for direct tool schemas and `search_tools` for extension discovery; open specialized references only when your task reaches that branch.

## Task Routing

Pick the branch that matches the request before running project setup:

| Task | Entry path | Done when |
| --- | --- | --- |
| **Read-only inspection** (PNG/BMP/WebP, colors, layers) | `review_frame` (`frame_index=1`, `grid_mode="none"`), `get_color_stats`, `get_sprite_info`, or `get_palette`. Make zero project edits, skip canvas creation, and omit `save_preview_to` unless asked. | Requested visual or metadata facts are answered; source files and layer visibility stay unchanged. |
| **New artwork** (sprite, icon, set, block, animation) | `create_canvas` (pass known `initial_layers`, `layer_groups`, `palette`) or `call_tool` -> `create_layered_sprite` / `create_minecraft_block` / `merge_sprites_as_frames` -> `draw_sprite_maps` or [Drawing recipes](references/drawing-recipes.md) -> `review_frame` -> export as needed. Share one canvas with `layer_groups` and named slices for multi-piece sets. Open [Pixel Art Craft](references/pixel-art-craft.md) for craft gates, or [Minecraft Textures](references/minecraft-textures.md) for cube nets, plants, and layered timelines. | 1× readability (or 3D block/plant checks) and requested deliverable format are verified without running unneeded diagnostic passes. |
| **Localized edit or PNG atlas patch** | Existing `.aseprite`: `get_sprite_info` for exact `layers[].path` and frame count -> tight ROI baseline/readback -> atomic `draw_sprite_maps` -> same-boundary `before_id` review. Existing PNG atlas: open [Atlas & UI Migration](references/atlas-and-ui-migration.md). | Committed changes stay within the target region and post-edit state is verified. |
| **Side-by-side comparison / showcase** | `review_contact_sheet` with original projects, frames, or slices (choose exactly one of `filenames`, `frame_indices`, `slice_names`; choose proportional `scale` or equal-area `panel_size`). Open [Contact sheets](references/pixel-art-craft.md#contact-sheets) for CJK titles and layouts. | Comparison image answers the review question; sources stay unchanged; save via `save_preview_to` only when asked. |
| **Export finished artwork** | Hide or delete only scratch/reference layers created for this task (keep user art layers intact). Export with `export_frame`, `export_sprite`, `export_tag`, or a `call_tool` exporter; open [Animation & Spritesheets](references/animation-and-spritesheets.md) or [Minecraft Textures](references/minecraft-textures.md) when those formats apply. | Receipt paths, dimensions, and applicable transparency, timing, or sidecar metadata match the deliverable. |

Choose character grids (`draw_sprite_maps`), geometry (`draw_geometry` / `draw_ellipse_at` / `draw_bevel_panel`), or a hybrid based on silhouette complexity, surface detail, and deliverable purpose—treat canvas size tiers as guidance rather than hard cutoffs.

## Cross-Task Invariants

- **Paths & active project**: New projects (`create_canvas`, `create_layered_sprite`, `create_atlas_project`, `create_minecraft_block`, `merge_sprites_as_frames`) require an absolute path unless `ASEPRITE_MCP_WORKSPACE` is configured. Creating a project or succeeding on `draw_sprite_maps` with an explicit `filename` updates the session active file (even when unchanged or when inline review fails); `export_slice_project` and external raster inspections leave the active file unchanged. Always pass explicit `filename` (or `filenames`) across multiple or parallel targets.
- **1-based frames & channels**: Frame indices start at 1. Invoke direct server tools by name (`invocation="direct"`). For extensions (`invocation="call_tool"`), search by English or Chinese intent with `search_tools` (`brief` reports `effect`, `effect_note`, `distinction`, and choice rules). Always keep and inspect `match_kind`: take index 0 directly only on `exact` (or `intent` after confirming `distinction`); on `ambiguous` or `fallback`, compare output format, layer preservation, and bounds behavior before choosing. Fetch one contract via `search_tools(query="<exact name>", detail="call", limit=1)` (`detail="full"` for output schema and extra examples), and invoke via `call_tool`. Use `run_lua_script` only after `search_tools` confirms no dedicated tool fits.
- **Scale & slice boundaries**: `review_frame` and inline `review.preview_scale` accept integer `1–8` or `"auto"`; use `review_contact_sheet.scale` for `1–16` or `"auto"`. Use `create_slice` for fixed frames preserving transparent padding (such as bottom-aligned sprouts or cube slots); `create_group_slices` crops to visible pixel bounds and drops outer empty space. Only `draw_sprite_maps` (`maps[].slice_name`), `draw_geometry`, `outline_cel`, and `drop_shadow` accept `slice_name` to shift coordinates to the slice origin and clip writes to that slice (reporting `outside_slice`); other drawing/filter tools remain canvas-global.
- **`next` templates**: `next[].when` may carry a starter template—fill real rows, colors, and every `missing_args` entry before calling.
- **Read-only vs. write boundaries**:
  - Keep read-only QA strictly read-only: never call `set_layer_visibility` or other `edit_project` tools on an inspected project. Use `review_frame` with `preview_mode="layer"` (reads raw selected cels independent of visibility; note a raw cel view is not a multi-layer composite minus hidden layers) or review the current composite. If multi-layer isolation is required without mutating the source, `copy_sprite` to a temporary copy first. During active authoring, record and restore visibility after any temporary toggle.
  - Palette tools have distinct effects: `get_palette` reads stored palette slots (read-only), `get_color_stats` counts visible frame colors (read-only, native + external PNG/BMP/WebP), `extract_palette` is **conditional-write** (read-only on external rasters, **overwrites the stored palette** on native `.aseprite`), and `set_palette` / `create_canvas(palette=...)` / `draw_sprite_maps(sync_palette=true)` write the stored palette.
  - `animation_sanitize` is **conditional-write**: pass `report_only=true` to inspect without saving.
- **Lossless indexed PNG (`png_encoding`)**: Pure PNG exporters accept `png_encoding`: `"default"` keeps Aseprite's PNG, `"auto"` replaces it only when a lossless indexed PNG is strictly smaller, and `"indexed"` requires lossless indexed output (failing without publishing when distinct RGBA entries exceed 256). Indexed encoding normalizes all `alpha=0` pixels to `(0, 0, 0, 0)` and reports its result in the receipt `summary`.

## Grid Editing, Patching & Diff Recovery

### Palette Mapping & Dot (`.`) Erase Semantics

- **Two distinct palettes**: `create_canvas.palette` and `set_palette` store an ordered color list on the project (used by `quantize_to_palette`, not character grids). `draw_sprite_maps.palette` assigns single characters to hex colors for that call; a map's own `palette` replaces the batch-level `palette` completely rather than merging.
- **Choose the dot (`.`) behavior explicitly**:
  1. **Round-trip rectangle replace (`cel.edit`)**: `review_frame` with `grid_mode="full"` pre-populates `cel.edit` with `erase_transparent=true` and `create_if_missing=false`. Every `.` clears that pixel—keep all unedited pixels inside the ROI intact in `rows`.
  2. **Additive paint / local stroke**: New maps and `get_sprite_map` outputs default to `erase_transparent=false`, so `.` preserves underlying pixels. When adapting `cel.edit` only to paint new strokes, shrink to a tight ROI or explicitly set `erase_transparent=false`.
  3. **Explicit rectangle erase**: Pass `palette: {}`, all-`.` `rows`, `erase_transparent=true`, and `create_if_missing=false`. To erase and redraw in one atomic commit, place the erase map before the draw map in `maps`.
- **Cross-rectangle palette safety**: Independent `get_sprite_map` reads auto-assign characters from `"0"` onward and can map the same character to different colors. Keep each readback's own `palette` on its map; to share one palette across two reads, pass the first readback's `palette` into the second `get_sprite_map` and use the extended palette returned by the second read.

### Review Grids, `cel.edit`, Snapshots & Failure Recovery

- **Default `grid_mode` differs by entry point**: Standalone `review_frame` defaults to `grid_mode="full"` (pass `grid_mode="none"` for lightweight visual or diff checks); inline `draw_sprite_maps(..., review=...)` defaults to `grid_mode="none"`.
- **Check `cel.edit` before writing**: Only `grid_mode="full"` emits `cel.edit`, and it is still `null` when `cel.status` is `"missing_cel"`, `"omitted"`, or `"palette_capacity"`. Target a small ROI and exact `layer_name` / `layer_names`, and confirm `cel.edit` is non-null before modifying a copy.
- **Snapshot boundaries (`before_id`)**: `before_id` is session-local (subject to cache eviction) and requires the exact same absolute `filename`, `frame_index`, `region`, and a subset of recorded layers. If a snapshot expires, capture a fresh baseline of current state without claiming it proves prior unchangedness.
- **Receipt & preview-failure recovery**: Check `data.write_status` (`"committed"` vs `"unchanged"`) and per-patch `patches[]` (`status`, `changed_pixels`, `changed_bounds`). On commit, `data.layer_paths` lists targets modified along the way (empty when unchanged). If a write commits (`write_status="committed"`) and its inline review fails (such as a preview-budget error returning `retry_preview_scale`), retry **only `review_frame`** with the suggested scale (or smaller region/split backgrounds)—preserve a valid `before_id` and never replay the write.

### External Reference Images & Draft Import

- **Read-only raster inspection**: External `.png`, `.bmp`, and `.webp` files work read-only in `review_frame` (`frame_index=1`, no `layer_name`/`layer_names`), `get_sprite_map`, `get_color_stats`, `extract_palette`, `review_contact_sheet`, and `call_tool` -> `inspect_pixel_quality` without changing the active project. Single square `.png` textures also work read-only in `call_tool` -> `review_minecraft_plant` and `review_minecraft_block` (`cube_all`; exports require a native `.aseprite`/`.ase` project).
- **Import onto a layer**: `import_image_as_layer` imports a single-frame 8-bit PNG, BMP, or WebP into an RGB project (with optional resize, `chroma_key`, `alpha_threshold`, `remove_isolated`). Check `write_status` (`"unchanged"` means nothing was published), `outcome`, target origin, and `overlap` visible counts before relying on the result.

### Core Request Templates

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

## Specialized References

Open only the reference matching your current branch:

- **[Drawing recipes](references/drawing-recipes.md)**: Polygons, paths, ellipses/circles, scattered pixels, dither gradients, native outlines, and sharing one palette between `draw_geometry` and `draw_sprite_maps`.
- **[Pixel Art Craft](references/pixel-art-craft.md)**: New pixel-art scale craft, semantic layer stacks and color ramps, sequential 1× review gates, `inspect_pixel_quality` interpretation, seamless tiles, variants, and [Contact sheets](references/pixel-art-craft.md#contact-sheets) with CJK titles or `panel_size`.
- **[Atlas & UI Migration](references/atlas-and-ui-migration.md)**: Migrating existing PNG atlases (`create_atlas_project` / `create_group_slices` / `export_atlas` / `export_group_sprites`), patching selected atlas regions without collateral edits, >62-color ROI fallbacks, and decoded RGBA / hidden-RGB fidelity checks.
- **[Animation & Spritesheets](references/animation-and-spritesheets.md)**: Multi-frame timelines, cross-project merging/frame copying, eased tweens/oscillations, onion-skin / `compare_frames` / `audit_animation` / `animation_sanitize` QA, and exporting GIFs, tags, spritesheets, or static frame PNGs.
- **[Minecraft Textures](references/minecraft-textures.md)**: Minecraft Java Edition item/block textures, worn armor (`layer_1`/`layer_2`), single-canvas sliced sets, `.png.mcmeta` animated strips, [Opaque Full Cubes](references/minecraft-textures.md#opaque-full-cubes) (`create_minecraft_block`, `review_minecraft_block`, `export_minecraft_block`), [Single-Block Plants & Crops](references/minecraft-textures.md#single-block-plants--crops-java-edition) (`cross`/`crop` 3D preview & blockstate export), [Maintain Existing Textures](references/minecraft-textures.md#maintain-existing-textures) (`export_static_textures`, `merge_sprites_as_frames`, `copy_layers_between_sprites`), and [Vanilla GUI Sprite Delivery (Java Edition 1.20.2+)](references/minecraft-textures.md#vanilla-gui-sprite-delivery-java-edition-1202).
