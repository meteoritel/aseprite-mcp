# Static textures

Use `export_static_textures` to update PNGs while keeping existing models, blockstates and sidecars. Pass the texture folder as `output_directory`. Select one source mode.

| Source | Selection | Naming fields |
| --- | --- | --- |
| Full canvas frames | `frame_index`, ordered `frame_indices`, `tag_name` or the full timeline by default | `{frame_index}` starts at 1, `{stage_index}` starts at 0 within the selection |
| Single-frame atlas | `slice_names` crops fixed rectangles from the visible composite | `{slice_name}` |
| Block slots | `block_template` isolates matching groups. Add `slice_names` to select slots | `{slice_name}` |

Supply one `filename_pattern` or a list of distinct `filenames` in selection order. Use plain PNG filenames. All patterns support `{stem}`. Frame numbers accept padding such as `{stage_index:02d}`. For a single stage update, use the existing filename explicitly because the selected stage index starts at zero.

**Example (`call_tool` -> `export_static_textures`)**:

```json
{"name":"export_static_textures","arguments":{"filename":"D:/art/mint.aseprite","tag_name":"growth","filename_pattern":"mint_stage_{stage_index}.png","output_directory":"D:/mod/src/main/resources/assets/example/textures/block","dry_run":true,"overwrite":"textures"}}
```

## Publication options

For static textures and Minecraft exports, `dry_run=true` returns `changes` for each target. Check `created`, `modified`, `unchanged` and `conflict`. A conflict stops the entire batch. `files` lists only paths written.

- `overwrite="none"` protects existing content and is the default for `export_static_textures`.
- `"textures"` permits PNG changes and is the default for Minecraft exporters.
- Minecraft exporters also accept `"all"` to replace planned JSON, including metadata.

PNG comparison uses decoded RGBA pixels. JSON comparison uses parsed values. Equal content keeps its original bytes. [PNG encoding](../SKILL.md#png-encoding) applies to new and modified textures. Existing sidecars outside the plan must be valid JSON objects without animation metadata.
