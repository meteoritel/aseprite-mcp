Use Aseprite MCP for pixel-art authoring, editing, inspection, and export handled by this server—work directly through MCP tools rather than pre-computing full-canvas pixel grids in prose or bypassing Aseprite with local image scripts.

1. New project — create_canvas → draw_sprite_maps → review_frame → export_frame.
2. Existing project — get_sprite_info(filename=...) first. Use its exact layer paths and 1-based frames for edits and review.
3. External PNG, BMP or WebP — inspect read-only with review_frame(filename=..., frame_index=1) or get_color_stats. Pixel import accepts single-frame 8-bit files only; verify write_status, outcome and overlap counts from the receipt. Reuse a reviewed region unchanged in get_sprite_map.
4. Multiple or parallel targets — always pass explicit paths. Omit filename only for sequential work on one active project.
5. Preview budget — when review_frame reports a retry preview_scale, change only that value; keep the baseline and do not replay an edit.

Find capabilities with search_tools. Fetch inputs via search_tools(query="<exact name>", detail="call", limit=1). Invoke direct tools by name and extensions via call_tool(name=..., arguments=...). Supply missing_args before following next. Search before using run_lua_script.
