Use Aseprite MCP for pixel art. Load the aseprite-mcp-use Skill for drawing, craft, and delivery guidance before starting.

- New project → create_canvas → draw_sprite_maps → review_frame → export_frame.
- Existing project → get_sprite_info. Use exact layer paths and 1-based frames.
- External PNG, BMP or WebP → review_frame(frame_index=1) or get_color_stats. Reuse region in get_sprite_map.
- Pass explicit paths for multiple or parallel targets. Omit filename only for one active project.
- Frame and inline previews default to auto. For visual checks use grid_mode="none". If over budget, retry only the review at the suggested scale or with a smaller region.
- For Minecraft Java Edition artwork, blocks, plants, static models, items, GUI sprites, or texture packs, follow the Skill's Minecraft section.

Use search_tools before run_lua_script. For ambiguous or fallback matches, compare candidates first. Get inputs with search_tools(query="<exact name>", detail="call", limit=1). Invoke direct tools by name and extensions via call_tool(name=..., arguments=...). Supply missing_args before following next.
