# Minecraft Java Edition Texture Guide

Consult this reference when authoring Minecraft Java Edition textures, animated strips, or item sets with Aseprite MCP.

## Multi-Background Preview Presets

Verify silhouettes, semi-transparent glow, and contrast against in-game surfaces using `review_frame` or `review_contact_sheet`:

- `mc_hud`: Dark HUD panel background (`#303034`).
- `mc_slot`: Standard inventory slot gray (`#8B8B8B`).
- `mc_dark`: Deep dark background (`#0E161C`).
- Recommended inspection call for items/icons:
  `review_frame({"frame_index": 1, "backgrounds": ["mc_dark", "mc_slot", "light", "checker"], "preview_scale": "auto", "thumbnail_sizes": ["native", 32], "grid_mode": "none"})`
- Compare native `.aseprite` drafts directly beside vanilla `.png` references using:
  `review_contact_sheet({"filenames": ["D:/art/item.aseprite", "D:/art/vanilla_ref.png"], "backgrounds": ["mc_hud", "mc_slot"]})`

## Java Edition Delivery Rules

- **Single static or animated texture (`export_minecraft_texture`)**:
  - Single frame outputs a canvas-sized `.png`; pass `emit_mcmeta="always"` when an empty `{}` `.png.mcmeta` sidecar is required for a static frame.
  - Multi-frame timelines or `tag_name` export an unpadded vertical strip with `.png.mcmeta` using 0-based frame indices and exact game ticks (`duration_ms` MUST be a positive multiple of `50` ms—set via `set_frame_duration` / `set_frame_duration_all` before exporting).
- **Batch item/armor sets on one canvas (`export_slices_to_minecraft`)**:
  - Define named regions via `call_tool("create_slice", ...)`.
  - Batch export via `call_tool("export_slices_to_minecraft", {"filename": "...", "output_directory": "...", "slice_names": [...]})` on single-frame projects (emits `<slice>.png` and `{}` `<slice>.png.mcmeta` per slice).
- **Mod icons / documentation renders**: Use `export_frame(frame_index=1, output_filename="...", scale=4)` or `export_sprite` rather than `export_minecraft_texture`.
