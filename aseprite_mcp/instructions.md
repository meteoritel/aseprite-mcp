Use Aseprite MCP for pixel art. Load the aseprite-mcp-use Skill for drawing and delivery guidance before starting.

- New project → create_canvas → draw_sprite_maps → review_frame → export_frame.
- Existing project → get_sprite_info. Use exact layer paths and 1-based frames.
- External PNG, BMP or WebP → review_frame(frame_index=1) or get_color_stats. Reuse region in get_sprite_map.
- Pass explicit paths for multiple or parallel targets. Omit filename only for one active project.
- On a preview budget error, retry only the review with the suggested preview_scale.
- Minecraft static block models (glass, slabs, stairs, custom boxes, or existing model JSON) → `create_minecraft_model` → `review_minecraft_model` (`uv_overlay=true` for 2D UV wireframes) → `export_static_textures` (existing `model_path`, keeps JSON) or `export_minecraft_model` (new `preset`/`elements`). A single static PNG needs no setup. Follow `next` to reuse UVs and preview exports.

Use search_tools before run_lua_script. For ambiguous or fallback matches, compare candidates first. Get inputs with search_tools(query="<exact name>", detail="call", limit=1). Invoke direct tools by name and extensions via call_tool(name=..., arguments=...). Supply missing_args before following next.
