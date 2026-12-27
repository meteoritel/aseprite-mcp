# Animation & Spritesheets

Use this guide when authoring multi-frame pixel animations, applying eased motion or cycles, running animation QA, or exporting GIFs, tags, and spritesheets. For static pixel craft, contours, and 1× value diagnosis, see [Pixel Art Craft](pixel-art-craft.md).

## 1. Timeline Setup & Layer Isolation

- **Keep static and moving parts on separate layers**: Place fixed bases or backgrounds on their own layer and moving parts (limbs, cape, weapon, FX) on dedicated layers or `layer_groups` so cel offsets, tweens, and opacity/scale animations only affect the intended part.
- **Initialize frames, timing, and tags** (core MCP tools):
  - `add_frames` (`count=N`, optional `duration_ms=100`) to append frames; pass `count=1` for one frame.
  - `set_frame_duration_all` (`duration_ms=100`) for uniform cadence. Use `call_tool` -> `set_frame_durations` with a `frames` list of `{frame_index, duration_ms}` items to set selected 1-based frames in one native edit.
  - `set_tag` (`name`, `from_frame`, `to_frame`, `direction` in `"forward"`, `"reverse"`, `"pingpong"`, `"pingpong_reverse"`) to label distinct cycles inside one `.aseprite` file.
- **Reuse cels across frames** (`call_tool`):
  - `propagate_cels` to copy static layers (e.g., shadow, torso, background) across a frame range without redrawing.
  - `copy_frame`, `propagate_frame_to_range`, or `duplicate_frame_range` to build base cycles before adding breakdown/follow-through edits.
- [Assemble or update layered timelines](#assemble-or-update-layered-timelines) for cross-project transfers.

## 2. Keyframing & Eased Motion

Choose hand-drawn pixel frames vs. procedural cel motion based on the movement:

- **Deforming shapes (smears, cloth folds, expressive turns)**: Draw key frames and breakdowns on the target layer with `draw_sprite_maps`, then compare the keyframe strip at 1× with `review_contact_sheet` (`frame_indices=[...]`, `scale=1`) to verify silhouette readability across frames.
- **Rigid or secondary motion (bobbing, floating, recoils, fade-ins, pulse)** (`call_tool`):
  - `tween_cel_positions_eased` with `easing="linear"` for constant speed or `"smoothstep"` for eased motion.
  - `oscillate_cel_positions` (`amplitude_x`, `amplitude_y`, `cycles`, `phase_deg`) for seamless idle breathing, bobbing, or hover loops.
  - `tween_cel_opacity_eased` / `tween_cel_scale_eased` for ghosting, glow pulses, or impact flashes.
  - `offset_cel_positions` / `set_cel_position` for pixel-exact anchor corrections across frames. Pass `layer_names` (mutually exclusive with `layer_name`) with exact paths to apply one offset across multiple layers in the same frame range.

## 3. Animation Review & QA Gate

Choose checks that match the animation.

1. **Keyframe strip & silhouette clarity**: Call `review_contact_sheet` with `filename`, `frame_indices` (up to 16 frames per sheet), `backgrounds=["dark", "light", "checker"]`, and `scale=1` (or `"auto"` / integer 1–16) to inspect proportions, outline weight, and silhouette readability.

Requires an existing multi-frame `.aseprite` project with at least 4 frames:

**Example (`review_contact_sheet`)**:

```json
{"filename": "D:/art/hero.aseprite", "frame_indices": [1, 2, 3, 4], "backgrounds": ["dark", "light", "checker"], "scale": 1}
```

2. **Motion arc & anchor drift**: Call `call_tool` -> `render_onion_skin` (`frame_index`, `before=1`, `after=1`, `scale=4`, `ghost_opacity=100`) on key breakdown frames. Inspect the inline PNG for motion arcs and grounded anchors; pass `output_filename` only if you want a persistent copy after the session.
3. **Frame-to-frame & loop seam check**: Call `call_tool` -> `compare_frames` (`frame_a`, `frame_b`) on adjacent frames and on `(last_frame, first_frame)` to confirm zero accidental duplicate frames, clean loop wrap-around, and bounded `changed_bounds`.
4. **Structural timeline QA** (for complex multi-layer/multi-tag sprites, `call_tool`):
   - `validate_scene` (read-only) to check that `required_layers` exist and have cels across the target frame range.
   - `audit_animation` (read-only) to check bounding-box overlaps for `overlap_pairs` and out-of-range activity against `layer_frame_ranges`.
   - `animation_sanitize` (**conditional-write**): always run with `report_only=true` first to inspect proposed fixes without saving; omit `report_only=true` only when applying repairs is intended.
5. **Tileable animations**: If an animated texture must also tile seamlessly (water, lava, conveyor), call `review_frame` with explicit `frame_index`, `tile_preview=true`, `preview_scale="auto"`, `grid_mode="none"` on representative frames to check seam continuity across the loop.

## 4. Exporting Animations & Spritesheets

Hide or remove only scratch/reference layers created for this task (`set_layer_visibility` / `delete_layer`; keep user artwork layers intact), then choose the target delivery format:

| Deliverable | Channel | Tool & key options |
| --- | --- | --- |
| **GIF or numbered PNG sequence for one tag** | MCP | `export_tag` (`tag_name`, `output_filename`, `scale=1`) |
| **Whole-sprite animated GIF or PNG sequence** | MCP | `export_sprite` (`output_filename`, `format="gif"` or `"png"`) |
| **Separate GIFs for layer groups or named slices** | `call_tool` | `export_animation_gifs` (`targets=[...]`, optional `tag_name` or `start_frame`+`end_frame`) |
| **Spritesheet + optional Aseprite JSON** | `call_tool` | `export_spritesheet` (`output_filename`, `sheet_type` in `horizontal`/`vertical`/`rows`/`columns`/`packed`, optional `data_filename`, `data_format`, `list_tags`, `padding`, `scale`, `tag_name`) |
| **Per-layer PNGs** | `call_tool` | `export_layers` (`output_directory`, `include_hidden=false`) |
| **Static per-frame or per-slice PNGs preserving JSON/sidecars** | `call_tool` | `export_static_textures` (`dry_run` / `overwrite` safety; see [Static delivery](static-delivery.md)) |
| **Minecraft Java Edition animated strip + `.png.mcmeta`** | `call_tool` | `export_minecraft_texture` (see [Items, GUI and strips](minecraft/items-and-gui.md#java-edition-2d-delivery) for 50ms tick rules) |

For lossless indexed images see [PNG encoding and RGBA fidelity](static-delivery.md#png-encoding-and-rgba-fidelity).

Fetch the exact `export_animation_gifs` contract with `search_tools(query="export_animation_gifs", detail="call", limit=1)`. Give each target its own `output_filename` and select it with an exact `group_path` or a `slice_name`. A group uses one crop around its visible pixels across the chosen frames; add `slice_name` to a group target to preserve a fixed rectangle with transparent margins. Choose the entire timeline, an existing `tag_name`, or an inclusive `start_frame` and `end_frame` pair.

For playback at a larger size, add `preview` with its own `output_filename` and integer `scale` (2–64). The primary GIF is exported at 1× and the preview uses nearest-neighbor scaling. Read encoded frame durations and repeat count in `gif_artifacts`, or call `call_tool` -> `inspect_gif` on an existing `.gif`. Aseprite encodes GIF delays in 10 ms units, so a 57 ms frame can be reported as 50 ms. GIF transparency is binary. Use `review_contact_sheet` with the GIF paths in `filenames` and a 1-based `frame_index` to compare decoded stills inline.

## Assemble or Update Layered Timelines

Use `merge_sprites_as_frames` for a new timeline. Supply equal-sized RGB projects with compatible layer order and properties. Choose `frame_index` for every multi-frame source. The merge keeps nested paths, frame durations and absent cels. Use `palette_policy="first"` to adopt the first palette when stored palettes differ.

**Example (`call_tool` -> `merge_sprites_as_frames`)**:

```json
{"name":"merge_sprites_as_frames","arguments":{"sources":[{"filename":"D:/art/sprout.aseprite"},{"filename":"D:/art/bloom.aseprite","frame_index":2}],"filename":"D:/art/mint.aseprite","tag_name":"growth"}}
```

Use `copy_layers_between_sprites` on an existing target. `source_frame_indices` defaults to all source frames in order. `target_start_frame` defaults to 1. Target durations and frames outside the mapped range stay intact.

- `replace=false` fills empty positions only. `create_missing_frames=false` requires the range to fit the current timeline.
- `missing_layer` and `missing_cel` default to `"preserve"`. Use `"clear"` with `replace=true` to remove mapped cels, or `"error"` to reject missing content.
- A new nested leaf needs an existing parent group. Follow `next` to compare the destination frames.

**Example (`call_tool` -> `copy_layers_between_sprites`)**:

```json
{"name":"copy_layers_between_sprites","arguments":{"source_filename":"D:/art/sprout.aseprite","target_filename":"D:/art/mint.aseprite","layer_names":[["stem"],["flowers"]],"source_frame_indices":[1],"target_start_frame":1,"missing_layer":"clear","missing_cel":"clear"}}
```
