# Aseprite MCP Protocol

## Mandatory Rules

- **NO PRE-COMPUTATION OR LOCAL SCRIPTS**: NEVER pre-compute or write out raw pixel grids, ASCII sprite arrays, or local Python/Pillow scripts before or instead of calling MCP tools. ALWAYS author, edit, inspect, and export sprites directly through Aseprite MCP tools.
- **FOLLOW THE 4-STEP ORDER**:
  1. **Step 1 (Init)**: Call `create_canvas` (or `call_tool("create_layered_sprite", ...)`) FIRST to create and anchor an active `.aseprite` project. (Skip Step 1 only when inspecting an existing `.aseprite` file or read-only `.png`/`.bmp`/`.webp` image via an explicit `filename`.)
  2. **Step 2 (Draw / Edit)**: Call `draw_sprite_maps`, `draw_sprite_map`, `draw_*`, `add_layer`, `add_frame`, or extension FX/geometry tools via `call_tool`. Check `search_tools` before writing `run_lua_script`.
  3. **Step 3 (Review)**: Call `review_frame` (or `review_contact_sheet`) to inspect rendered PNGs and verify visual output. Reuse `snapshot_id` via `before_id` when iterating.
  4. **Step 4 (Export)**: Call `export_sprite`, `export_frame`, `export_tag`, or `call_tool` exporters (`export_spritesheet`, `export_layers`, `export_minecraft_texture`, `export_slices_to_minecraft`).
- **ACTIVE FILE & CONCURRENCY**: Single-file calls may omit `filename` after Step 1. Parallel multi-file calls MUST pass explicit `filename` on every call.
- **FOLLOW `next` & ERROR RECOVERY**: Every tool response returns a machine-readable `next` list. Out-of-order calls fail with the required step and corrective tool name.

## Minimal Cheat Sheet (No `$defs` Lookup Required)

- **Step 1 — Init project**:
  `create_canvas({"width": 16, "height": 16, "filename": "D:/art/sprite.aseprite", "initial_layers": ["base", "detail"]})`
- **Step 2 — Draw layers in one commit**:
  `draw_sprite_maps({"palette": {"A": "#8B5A2B", "B": "#F2C48D"}, "sync_palette": true, "maps": [{"layer_name": "base", "frame_index": 1, "rows": [".AA.", "AAAA"]}]})`
- **Step 2 — Single-region edit (flat args)**:
  `draw_sprite_map({"layer_name": "detail", "frame_index": 1, "x": 1, "y": 1, "rows": ["B."], "palette": {"B": "#F2C48D"}, "erase_transparent": true})`
- **Step 3 — Visual review**:
  `review_frame({"frame_index": 1, "backgrounds": ["dark", "light", "checker"], "grid_mode": "none", "preview_scale": "auto"})`
- **Step 4 — Export PNG**:
  `export_frame({"frame_index": 1, "output_filename": "D:/art/sprite.png", "scale": 1})`
- **Extension tools**:
  `search_tools({"query": "<intent>", "detail": "full", "limit": 1})` -> `call_tool({"name": "<tool>", "arguments": {...}})`
