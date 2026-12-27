Use Aseprite MCP for pixel art. Load the aseprite-mcp-use Skill for drawing and delivery guidance before starting.

- New project → create_canvas → draw_sprite_maps → review_frame → export_frame.
- Existing project → get_sprite_info. Use exact layer paths and 1-based frames.
- External PNG, BMP or WebP → review_frame(frame_index=1) or get_color_stats. Reuse region in get_sprite_map.
- Pass explicit paths for multiple or parallel targets. Omit filename only for one active project.
- On a preview budget error, retry only the review with the suggested preview_scale.
- For Minecraft art, use the Skill's Minecraft pixel art guide. Use the full-cube tools for opaque cube nets and the plant tools for growth stages.
- Static Java models → review existing JSON with `review_minecraft_model(model_path=...)` or start a layered project with `create_minecraft_model`. Check `diagnostics` and slot-local `uv_mappings` before painting. Carry the shape and version in `next` into 3D review with `uv_overlay=true`. Preview PNG-only edits with `export_static_textures` for existing JSON or publish new boxes with `export_minecraft_model`.

Use search_tools before run_lua_script. For ambiguous or fallback matches, compare candidates first. Get inputs with search_tools(query="<exact name>", detail="call", limit=1). Invoke direct tools by name and extensions via call_tool(name=..., arguments=...). Supply missing_args before following next.
