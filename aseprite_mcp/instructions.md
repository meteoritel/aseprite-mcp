Use Aseprite MCP for pixel art. Load the aseprite-mcp-use Skill for drawing, craft, and delivery guidance before starting.

- New static asset → create_canvas → draw_sprite_maps with just the silhouette and large color planes. Include review={"frame_index":1,"thumbnail_sizes":["native"],"backgrounds":["mc_slot_frame","mc_hud"],"grid_mode":"none"} for an item; adapt backgrounds to the scene.
- Check the outline, angle and contrast at 1× in that response. Refine with draw_sprite_maps (`.` skips; erase_transparent=true clears dots), inspect_pixel_quality as needed, then export_frame or the matching exporter.
- Keep semantic groups and covered pixels with create_canvas and separate layer maps. Use create_layered_sprite only to split a visible composite into simple layers.
- Existing project → get_sprite_info. Use exact layer paths and 1-based frames.
- External PNG, BMP or WebP → review_frame(frame_index=1) or get_color_stats. Reuse region in get_sprite_map.
- Pass explicit paths for multiple or parallel targets. Omit filename only for one active project.
- Frame and inline previews default to auto. For visual checks use grid_mode="none". If over budget, retry only the review at the suggested scale or with a smaller region.
- For Minecraft Java Edition artwork, blocks, plants, static models, items, GUI sprites, or texture packs, follow the Skill's Minecraft section.

Use search_tools before run_lua_script. For ambiguous or fallback matches, compare candidates first. Get inputs with search_tools(query="<exact name>", detail="call", limit=1). Invoke direct tools by name and extensions via call_tool(name=..., arguments=...). Supply missing_args before following next.
