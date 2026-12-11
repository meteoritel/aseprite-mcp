# Aseprite MCP Protocol

## Mandatory Rules

- **NO PRE-COMPUTATION OR LOCAL SCRIPTS**: NEVER pre-compute full-canvas ASCII pixel grids in reasoning/prose or fall back to local Python/Pillow scripts instead of calling MCP tools. Author, edit, inspect, and export sprites directly through Aseprite MCP tools.
- **MCP & EXTENSION CHANNELS**: Invoke server-exposed MCP tools (`create_canvas`, `draw_sprite_maps`, `generate_color_ramp`, `review_frame`, `export_frame`, `search_tools`, `call_tool`, etc.) through the host's MCP tool interface (directly or via the host's MCP dispatcher). Execute extensions returned by `search_tools` with `invocation="call_tool"` through the `call_tool` MCP tool (`{"name": "<tool>", "arguments": {...}}`).
- **FOLLOW THE 4-STEP ORDER**:
  1. **Step 1 (Init)**: Run `create_canvas`, or discover `create_layered_sprite` or `create_atlas_project` and invoke it with `call_tool`, to create and anchor an active `.aseprite` project. (Skip Step 1 only when inspecting an existing `.aseprite` file or read-only `.png`/`.bmp`/`.webp` image with an explicit `filename`.)
  2. **Step 2 (Draw / Edit)**: Run `draw_sprite_maps`, `draw_sprite_map`, `add_layer`, `add_group`, `add_frames`, or extension tools via `call_tool`. Search `search_tools` before writing `run_lua_script`.
  3. **Step 3 (Review)**: Run `review_frame` or `review_contact_sheet` to inspect rendered PNGs. For frame diffs, pass the `snapshot_id` from `review_frame` as `before_id`. Contact sheets return comparison entries and an inline PNG.
  4. **Step 4 (Export)**: Run `export_sprite`, `export_frame`, `export_tag`, or discover specialized exports using `search_tools` with category `export`.
- **EXPLICIT `filename` DISCIPLINE**: Omit `filename` only in sequential single-file edits. Pass explicit `filename` on every call whenever multiple projects exist or run in parallel.
- **FOLLOW `next` & RECOVERY**: Successful responses include machine-readable `next` suggestions; out-of-order calls return the missing prerequisite and target step.

## Tool Arguments

Use `search_tools` with the exact tool name, `detail="full"` and `limit=1` for schemas and examples. Frame numbers start at 1. For ambiguous layer names, pass the exact array of path segments from `get_sprite_info`.
