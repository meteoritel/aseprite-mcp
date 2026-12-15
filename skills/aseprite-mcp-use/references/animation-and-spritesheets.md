# Animation & Spritesheets

Use this guide when authoring multi-frame pixel animations, applying eased motion or cycles, running animation QA, or exporting GIFs, tags, and spritesheets. For static pixel craft, contours, and 1× value diagnosis, see [Pixel Art Craft](pixel-art-craft.md).

## 1. Timeline Setup & Layer Isolation

- **Keep static and moving parts on separate layers**: Place fixed bases or backgrounds on their own layer and moving parts (limbs, cape, weapon, FX) on dedicated layers or `layer_groups` so cel offsets, tweens, and opacity/scale animations only affect the intended part.
- **Initialize frames, timing, and tags** (core MCP tools):
  - `add_frames(count=N, duration_ms=100)` to append frames. Use `count=1` for one frame.
  - `set_frame_duration_all(duration_ms=100)` for uniform cadence. Use `call_tool` -> `set_frame_durations(frames=[...])` to set one or more selected durations in one edit. Each item has a 1-based `frame_index` and `duration_ms`.
  - `set_tag(name="idle", from_frame=1, to_frame=4, direction="forward")` (`"forward"`, `"reverse"`, `"pingpong"`, `"pingpong_reverse"`) to label distinct cycles inside one `.aseprite` file.
- **Reuse cels across frames** (`call_tool`):
  - `propagate_cels` to copy static layers (e.g., shadow, torso, background) across a frame range without redrawing.
  - `copy_frame`, `propagate_frame_to_range`, or `duplicate_frame_range` to build base cycles before adding breakdown/follow-through edits.

## 2. Keyframing & Eased Motion

Choose hand-drawn pixel frames vs. procedural cel motion based on the movement:

- **Deforming shapes (smears, cloth folds, expressive turns)**: Draw key frames and breakdowns on the target layer with `draw_sprite_maps`, using `review_contact_sheet(frame_indices=[1, 2, 3, 4], scale=1)` to verify silhouette readability across frames.
- **Rigid or secondary motion (bobbing, floating, recoils, fade-ins, pulse)** (`call_tool`):
  - `tween_cel_positions_eased` (e.g., `easing="smoothstep"`) for smooth translation between start and end positions.
  - `oscillate_cel_positions` (`amplitude_x`, `amplitude_y`, `cycles`, `phase_deg`) for seamless idle breathing, bobbing, or hover loops.
  - `tween_cel_opacity_eased` / `tween_cel_scale_eased` for ghosting, glow pulses, or impact flashes.
  - `offset_cel_positions` / `set_cel_position` for pixel-exact anchor corrections across frames. Pass `layer_names` with exact paths to apply one offset across multiple layers in the same frame range.

## 3. Animation Review & QA Gate

Run animation checks in order before exporting:

1. **Keyframe strip & silhouette clarity**. Call `review_contact_sheet(filename=..., frame_indices=[...], backgrounds=["dark", "light", "checker"], scale=1)` to inspect proportions, outline weight, and silhouette readability. `scale` takes an integer from 1 to 16 or `"auto"`. For longer timelines, review up to 16 frames per sheet.
2. **Motion arc & anchor drift**: Call `call_tool` -> `render_onion_skin(frame_index=..., before=1, after=1, scale=4, ghost_opacity=100)` on key breakdown frames. Inspect the inline PNG for motion arcs and grounded anchors. Supply `output_filename` to keep a copy after the session.
3. **Frame-to-frame & loop seam check**: Call `call_tool` -> `compare_frames(frame_a=..., frame_b=...)` on adjacent frames and on `(last_frame, first_frame)` to confirm zero accidental duplicate frames, clean loop wrap-around, and bounded `changed_bounds`.
4. **Structural timeline QA** (for complex multi-layer/multi-tag sprites, `call_tool`):
   - `validate_scene` to check that `required_layers` exist and have cels across the target frame range.
   - `audit_animation` to check bounding-box overlaps for `overlap_pairs` and out-of-range activity against `layer_frame_ranges`.
   - `animation_sanitize` (`report_only=true` first) to inspect or repair missing cels, layer order, and out-of-range cels.
5. **Tileable animations**: If an animated texture must also tile seamlessly (water, lava, conveyor), run `review_frame(frame_index=..., tile_preview=true, preview_scale="auto")` on representative frames to check seam continuity across the loop.

## 4. Exporting Animations & Spritesheets

Hide or delete any guide/reference layers (`set_layer_visibility` / `delete_layer`) first, then choose the target delivery format:

| Deliverable | Channel | Tool & key options |
| --- | --- | --- |
| **GIF or numbered PNG sequence for one tag** | MCP | `export_tag(tag_name="walk", output_filename="D:/art/walk.gif", scale=1)` |
| **Whole-sprite animated GIF or PNG sequence** | MCP | `export_sprite(output_filename="D:/art/hero.gif", format="gif")` |
| **Separate GIFs for layer groups or named slices** | `call_tool` | `export_animation_gifs(targets=[...], tag_name="walk")` |
| **Spritesheet + optional Aseprite JSON** | `call_tool` | `export_spritesheet(output_filename="D:/art/sheet.png", sheet_type="horizontal", data_filename="D:/art/sheet.json", data_format="json-array", list_tags=true, padding=0, scale=1)` (supports `horizontal`, `vertical`, `rows`, `columns`, `packed`, and optional `tag_name`) |
| **Per-layer PNGs** | `call_tool` | `export_layers(output_directory="D:/art/layers", include_hidden=false)` |
| **Minecraft Java Edition animated strip + `.png.mcmeta`** | `call_tool` | `export_minecraft_texture` (see [Minecraft Textures](minecraft-textures.md) for 50ms tick rules) |

All pure PNG exporters accept `png_encoding`: `default` keeps the existing PNG, `auto` replaces it only when the lossless indexed PNG is strictly smaller, and `indexed` requires lossless indexed output (over 256 distinct RGBA entries returns an error and publishes nothing). This covers `export_frame`, `export_spritesheet`, `export_layers`, `export_group_sprites`, `export_atlas`, `export_minecraft_texture`, `export_slices_to_minecraft`, and `export_minecraft_gui_sprites`. The `summary` reports the choice for `auto` and `indexed`.

Fetch the input schema and example with `search_tools(query="export_animation_gifs", detail="call", limit=1)`. Give each target its own `output_filename` and select it with an exact `group_path` or a `slice_name`. A group uses one crop around its visible pixels across the chosen frames. Add `slice_name` to a group target to preserve a fixed rectangle with transparent margins. Choose the entire timeline, an existing tag, or an inclusive `start_frame` and `end_frame` pair.

For playback at a larger size, add `preview` with its own `output_filename` and integer `scale`. The primary GIF is exported at 1× and the preview uses nearest-neighbor scaling. Read the encoded frame durations and repeat count in `gif_artifacts`, or call `inspect_gif` on an existing result. Aseprite encodes GIF delays in 10 ms units, so a 57 ms frame can be reported as 50 ms. GIF transparency is binary. Use `review_contact_sheet` with the GIF paths in `filenames` and a 1-based `frame_index` to compare decoded stills inline.
