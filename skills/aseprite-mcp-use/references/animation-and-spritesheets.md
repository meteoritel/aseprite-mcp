# Animation & Spritesheets

Use this guide when authoring multi-frame pixel animations, applying eased motion or cycles, running animation QA, or exporting GIFs, tags, and spritesheets. For static pixel craft, contours, and 1× value diagnosis, see [Pixel Art Craft](pixel-art-craft.md).

## 1. Timeline Setup & Layer Isolation

- **Keep static and moving parts on separate layers**: Place fixed bases or backgrounds on their own layer and moving parts (limbs, cape, weapon, FX) on dedicated layers or `layer_groups` so cel offsets, tweens, and opacity/scale animations only affect the intended part.
- **Initialize frames, timing, and tags** (core MCP tools):
  - `add_frames(count=N, duration_ms=100)` to add frames (or `call_tool` -> `add_frame` for a single frame).
  - `set_frame_duration_all(duration_ms=100)` for uniform cadence, or `call_tool` -> `set_frame_duration(frame_index=..., duration_ms=...)` for accent holds/anticipations.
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
  - `offset_cel_positions` / `set_cel_position` for pixel-exact anchor corrections across frames.

## 3. Animation Review & QA Gate

Run animation checks in order before exporting:

1. **Keyframe strip & silhouette clarity**. Call `review_contact_sheet(filename=..., frame_indices=[...], backgrounds=["dark", "light", "checker"], scale=1)` to inspect proportions, outline weight, and silhouette readability. `scale` takes an integer from 1 to 16. For longer timelines, review up to 16 frames per sheet.
2. **Motion arc & anchor drift**: Call `call_tool` -> `render_onion_skin(frame_index=..., output_filename=..., before=1, after=1, scale=4, ghost_opacity=100)` on key breakdown frames to verify smooth arcs and ensure grounded anchors (feet, base, pivot) do not jitter unexpectedly.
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
| **Spritesheet + optional Aseprite JSON** | `call_tool` | `export_spritesheet(output_filename="D:/art/sheet.png", sheet_type="horizontal", data_filename="D:/art/sheet.json", data_format="json-array", list_tags=true, padding=0, scale=1)` (supports `horizontal`, `vertical`, `rows`, `columns`, `packed`, and optional `tag_name`) |
| **Per-layer PNGs** | `call_tool` | `export_layers(output_directory="D:/art/layers", include_hidden=false)` |
| **Minecraft Java Edition animated strip + `.png.mcmeta`** | `call_tool` | `export_minecraft_texture` (see [Minecraft Textures](minecraft-textures.md) for 50ms tick rules) |
