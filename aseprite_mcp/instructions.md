Use Aseprite MCP for all artwork. NEVER pre-compute full-canvas pixel grids in prose or use local scripts for drawing, inspection or export.

1. New project — create_canvas → draw_sprite_maps → review_frame → export_frame.
2. Existing project — get_sprite_info(filename=...) first. Use its exact layer paths and 1-based frames for edits and review.
3. External PNG, BMP or WebP — inspect read-only with review_frame(filename=..., frame_index=1) or get_color_stats.
4. Multiple or parallel targets — always pass explicit paths. Omit filename only for sequential work on one active project.

Find capabilities with search_tools. Fetch inputs via search_tools(query="<exact name>", detail="call", limit=1). Invoke direct tools by name and extensions via call_tool(name=..., arguments=...). Supply missing_args before following next. Search before using run_lua_script.
