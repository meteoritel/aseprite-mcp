# Aseprite MCP Protocol

## Mandatory Rules

- **NO PRE-COMPUTATION OR LOCAL SCRIPTS**: NEVER pre-compute full-canvas ASCII pixel grids in reasoning/prose or fall back to local Python/Pillow scripts instead of calling MCP tools. Author, edit, inspect, and export sprites directly through Aseprite MCP tools.
- **MCP & EXTENSION CHANNELS**: Invoke server-exposed MCP tools (`create_canvas`, `draw_sprite_maps`, `generate_color_ramp`, `review_frame`, `export_frame`, `search_tools`, `call_tool`, etc.) through the host's MCP tool interface (directly or via the host's MCP dispatcher). Execute extensions returned by `search_tools` with `invocation="call_tool"` through the `call_tool` MCP tool (`{"name": "<tool>", "arguments": {...}}`).
- **FOLLOW THE 4-STEP ORDER**:
  1. **Step 1 (Init)**: Run `create_canvas` (or `call_tool` -> `create_layered_sprite`) FIRST to create and anchor an active `.aseprite` project. (Skip Step 1 only when inspecting an existing `.aseprite` file or read-only `.png`/`.bmp`/`.webp` image with an explicit `filename`.)
  2. **Step 2 (Draw / Edit)**: Run `draw_sprite_maps`, `draw_sprite_map`, `draw_*`, `add_layer`, `add_group`, `add_frame`, or extension tools via `call_tool`. Search `search_tools` before writing `run_lua_script`.
  3. **Step 3 (Review)**: Run `review_frame` (or `review_contact_sheet`) to inspect rendered PNGs and verify visual output. Reuse `snapshot_id` via `before_id` when iterating.
  4. **Step 4 (Export)**: Run `export_sprite`, `export_frame`, `export_tag`, or `call_tool` exporters (`export_spritesheet`, `export_layers`, `export_minecraft_texture`, `export_slices_to_minecraft`).
- **EXPLICIT `filename` DISCIPLINE**: Omit `filename` only in sequential single-file edits. Pass explicit `filename` on every call whenever multiple projects exist or run in parallel.
- **FOLLOW `next` & RECOVERY**: Every response returns machine-readable `next` calls with explicit arguments; out-of-order calls return the missing prerequisite and target step.

## Minimal Cheat Sheet (No `$defs` Lookup Required)

- **Step 1 — Init (`create_canvas`)**:
  `{"width": 16, "height": 16, "filename": "D:/art/sprite.aseprite", "initial_layers": ["base", "detail"]}`
- **Step 2 — Batch draw (`draw_sprite_maps`)**:
  `{"filename": "D:/art/sprite.aseprite", "palette": {"A": "#8B5A2B", "B": "#F2C48D"}, "sync_palette": true, "maps": [{"layer_name": "base", "frame_index": 1, "rows": [".AA.", "AAAA"]}]}`
- **Step 2 — Localized patch (`draw_sprite_map`)**:
  `{"filename": "D:/art/sprite.aseprite", "layer_name": "detail", "frame_index": 1, "x": 1, "y": 1, "rows": ["B."], "palette": {"B": "#F2C48D"}, "erase_transparent": true, "create_if_missing": false}`
- **Step 3 — Visual review (`review_frame`)**:
  `{"filename": "D:/art/sprite.aseprite", "frame_index": 1, "backgrounds": ["dark", "light", "checker"], "grid_mode": "none", "preview_scale": "auto"}`
- **Step 4 — Export (`export_frame`)**:
  `{"filename": "D:/art/sprite.aseprite", "frame_index": 1, "output_filename": "D:/art/sprite.png", "scale": 1}`
- **Extensions (`search_tools` -> `call_tool`)**:
  `search_tools` `{"query": "<intent>", "detail": "full", "limit": 1}` -> `call_tool` `{"name": "<tool>", "arguments": {...}}`
