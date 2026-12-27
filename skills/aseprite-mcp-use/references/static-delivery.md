# Static delivery

Use `export_static_textures` to update PNGs while keeping existing models, blockstates and sidecars intact. Pass the texture folder as `output_directory` and select one source mode.

| Source | Selection | Naming fields |
| --- | --- | --- |
| Full canvas frames | `frame_index`, ordered `frame_indices`, `tag_name` or the full timeline by default | `{frame_index}` starts at 1, `{stage_index}` starts at 0 within the selection |
| Single-frame atlas | `slice_names` crops fixed rectangles from the visible composite | `{slice_name}` |
| Block slots | `block_template` isolates matching groups. Add `slice_names` to select slots | `{slice_name}` |

Supply one `filename_pattern` or a list of distinct `filenames` in selection order. Use plain PNG filenames. All patterns support `{stem}`. Frame numbers accept padding such as `{stage_index:02d}`. For a single stage update, pass the existing filename explicitly because the selected stage index starts at zero.

**Example (`call_tool` -> `export_static_textures`)**:

```json
{"name":"export_static_textures","arguments":{"filename":"D:/art/mint.aseprite","tag_name":"growth","filename_pattern":"mint_stage_{stage_index}.png","output_directory":"D:/mod/src/main/resources/assets/example/textures/block","dry_run":true,"overwrite":"textures"}}
```

## Publication options

For static texture and Minecraft exporters, `dry_run=true` returns `changes` for each target. Check `created`, `modified`, `unchanged` and `conflict`. A conflict stops the entire batch. `files` lists only written paths.

- `overwrite="none"` protects existing content and is the default for `export_static_textures` (which accepts `"none"` or `"textures"`).
- `overwrite="textures"` permits PNG changes and is the default for Minecraft exporters.
- `overwrite="all"` (Minecraft exporters) also replaces planned JSON, including metadata.

PNG comparison uses decoded RGBA pixels and JSON comparison uses parsed values; equal content preserves original bytes on disk. Existing sidecars outside the plan must be valid JSON objects without animation metadata.

## PNG encoding and RGBA fidelity

- For exporters with `png_encoding`, `"default"` keeps the generated PNG, `"auto"` uses lossless indexed output when smaller, and `"indexed"` requires at most 256 distinct RGBA entries per image.
- Compare decoded RGBA pixels rather than raw PNG bytes: re-exported PNGs can differ in compression streams while decoding identically.
- Indexed output (`"auto"` when indexed, or `"indexed"`) collapses every fully transparent pixel (`alpha == 0`) into palette index 0 `(0, 0, 0, 0)`. When hidden RGB values under `alpha == 0` are part of the target contract, keep `png_encoding="default"` and verify decoded RGBA directly.
