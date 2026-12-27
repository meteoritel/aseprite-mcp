# Static Java block models and face UVs

Use this guide for cuboids, sheets, custom face UVs, glass, and existing Java block model JSON. Use [Blocks and plants](blocks-and-plants.md) for standard opaque cube nets, wall comparisons, and crop stages. For painting decisions use [Minecraft pixel art](pixel-art.md).

## Pick the source and preserve it

| Task | Start | Deliver |
| --- | --- | --- |
| Inspect an existing model | `review_minecraft_model(model_path=..., uv_overlay=true)` reads pack PNGs directly. | Return findings or the requested preview. |
| Retexture an existing model | `create_minecraft_model(filename=..., model_path=...)` imports available PNGs into editable slices. Review with both paths. | `export_static_textures` for the affected PNGs. Keep parent models, JSON, and blockstates intact. |
| Build a new model | Choose a `preset` or design `elements`. Use `create_minecraft_model` for a new layered project or `review_minecraft_model` directly with existing artwork. | `export_minecraft_model` for the model, textures, and blockstate. |

Choose one of `model_path`, `preset`, and `elements`. The default shape is a cube. Keep the target `minecraft_version` and `front_facing` (default `"north"`) consistent. Projects created by `create_minecraft_model` embed their geometry, `uv_mode`, `minecraft_version`, `front_facing`, and guide metadata inside the `.aseprite` file, so `review_minecraft_model` and `export_minecraft_model` reuse that embedded spec from `filename` alone without repeating `elements`. Use `update_minecraft_model` to revise geometry, UVs, or `front_facing` while preserving all painted slot artwork (`overwrite=true` on `create_minecraft_model` recreates from scratch and clears pixels). `texture_size` only sizes newly created blank slots; review and export always read actual dimensions from project slices or PNGs. For standalone PNGs or projects without an embedded spec, retain the shape arguments in `next`.

### Existing model JSON

Pass a model file under `assets/<namespace>/models/`. The loader follows parent inheritance and texture variable chains. It searches explicit `resource_roots` in order, then the enclosing resource root. Supply unpacked parent models when needed. Built-in cube and plant templates cover common missing vanilla parents. Check `parent_chain`, `slots`, `slot_aliases`, and `diagnostics`. Display transforms and biome tinting are outside this static preview.

**Example (`call_tool` -> `review_minecraft_model`)**:

```json
{"name":"review_minecraft_model","arguments":{"model_path":"D:/pack/assets/demo/models/block/crate.json","views":["north","up"],"uv_overlay":true}}
```

When a texture is missing, provide its resource root, override its slot with a local PNG, or create the editable layout and paint the blank slot. Existing PNGs keep their dimensions, including rectangular atlases. Check `imported_slots` before painting. Use `import_existing_textures=false` for a deliberately blank project.

**Example (`call_tool` -> `create_minecraft_model`)**:

```json
{"name":"create_minecraft_model","arguments":{"filename":"D:/art/crate.aseprite","model_path":"D:/pack/assets/demo/models/block/crate.json"}}
```

Variables resolving to the same sprite share one slice named for the first used terminal slot. Follow `slot_aliases` through the mapping, e.g. `top` → `side`, then read `texture_references["side"]` for the sprite ID. Bind the shared sprite once. If an existing project stores the relevant artwork in the `top` slice, use `textures={"side":{"slice_name":"top"}}` and check both faces. A PNG-only change reaches every consumer of those pixels. To isolate one face, check whether the request allows changes to the model's UVs or texture references.

## Design the shape

Establish the front, footprint, height, main masses, and gaps at the expected viewing distance. For references with hidden sides, infer the simplest support and continuation of the visible material. Preserve geometry on texture-only requests. Before detailing a new shape, block in contrasting flat colors for major materials and review the silhouette from the front and an oblique view. Check that supports meet sloped caps without piercing the outer skin.

| Feature | Decide from the view |
| --- | --- |
| Frame, foot, lid, deep opening | Keep geometry where an oblique view reveals thickness, a changing silhouette, or an interior wall. Check the support actually meets the attached part. |
| Seams, rivets, shallow carving, moss | Paint into the supporting face. Give asymmetric symbols or unique damage their own UV space. |
| Grille, strap or foliage | Use a sheet with cutout holes when edge thickness is expendable. Check both sides and the grazing angle. Use boxes for bars that need visible depth. |
| Repeated parts | Check one representative joint, UV scale, and end grain first. For a rail meeting a post, stop at the post or inset the rail so their outer faces stay distinct. |

For new geometry, `cube`, `slab`, `stairs`, and `pane` use slot `all`. `framed_glass` has a `frame` and a double-sided `glass` sheet. These presets describe static shapes. Use explicit `elements` for different geometry or face assignments.

### Describe custom elements

- Coordinates use X east, Y up, and Z south. The normal block spans `[0,0,0]` to `[16,16,16]`. Element endpoints may extend from −16 to 32. Keep `from <= to`. One zero dimension makes a sheet with two possible faces.
- Tool arguments default to a complete box with texture slot `all`. Use lowercase slot names with digits, dots, dashes, or underscores. Reserve `particle`. Override a face's `texture`, `uv`, `rotation`, or `cull` in `faces`. Omitted overrides keep the generated faces. Set a face to `null` to omit it. In an existing Java JSON file, only listed faces render.
- Omit a fully buried face when it stays hidden. Preserve partially exposed faces or split the geometry to express the exposed part. Automatic `cullface` is for outward block boundaries that a neighbor can occlude. A half-height slab's top stays visible. Use `cull=false` on an override that must remain visible by a neighbor.
- Element `rotation` turns the box around its center or supplied `origin`. Use degrees, e.g. `rotation={"y":22.5,"origin":[8,8,8]}`. Optional `rescale` changes edge lengths. Leave it off for quarter turns. Face `rotation` turns the sampled image. A blockstate variant rotates the assembled model and can have its own UV locking rules.

### Example — a wooden beam

A beam running east–west has 12×4 side faces, 12×3 top and bottom, and 3×4 ends. Let the long faces share grain from a common origin and put the cut ends on a separate sprite.

**Example (`call_tool` -> `create_minecraft_model`)**:

```json
{
  "name": "create_minecraft_model",
  "arguments": {
    "filename": "D:/art/beam.aseprite",
    "minecraft_version": "1.21.1",
    "uv_mode": "auto_size",
    "elements": [{
      "from": [2,4,6], "to": [14,8,9], "texture": "grain",
      "faces": {"east":{"texture":"end"},"west":{"texture":"end"}}
    }]
  }
}
```

Inspect `diagnostics` and `uv_mappings` before detailing. At the default 16×16 slot size, this end grain occupies the upper-left 3×4 pixels of `end`. These rows are a local patch. Both ends sample it.

**Example (`draw_sprite_maps`)**:

```json
{"filename":"D:/art/beam.aseprite","maps":[{"frame_index":1,"slice_name":"end","layer_name":["end","base"],"x":0,"y":0,"rows":["LLM","MDL","MDM","LMM"],"palette":{"D":"#61402E","M":"#925F3E","L":"#BC8953"}}]}
```

Fill the long faces with connected grain along X. For a solid sprite keep unused texels opaque too, since Alpha classification considers the whole sprite. Check the long faces from above and from the side. A logo inside their shared area also appears on the top. Allocate a distinct rectangle or slot before painting a unique front.

## Read the face table

Use `uv_mappings[slot].faces` and identify the face by zero-based `element_index` plus local `direction`. Keep `rotation`, `mirrored_x`, `mirrored_y`, `cullface`, and `auto_uv` with its rectangle. The table retains the model's original element indices even if some elements have no drawable faces.

| Face | Local width × height before UV rotation |
| --- | --- |
| north / south | X × Y |
| east / west | Z × Y |
| up / down | X × Z |

- `auto_relative` projects by block position for continuous cuts. For equally turned faces it takes the matching pieces of the rotated whole sprite. A bottom slab's side uses `[0,8,16,16]`. Sampling the top half would keep the density but could break a plank seam.
- `auto_size` anchors the footprint at zero for local trims and repeated parts. Both automatic modes exchange the UV spans on 90° and 270° face turns, cap each span at 16, and keep the crop in bounds. Long surfaces may need a larger texture with explicit proportional regions or deliberate sections. A subregion does not repeat on its own.
- `stretch` maps the full sprite, useful for a deliberate uniform fill. Explicit `uv=[u1,v1,u2,v2]` selects the exact region. Reverse endpoints for a mirror. Face rotation accepts 0, 90, 180, or 270 degrees clockwise. A quarter-turned 12×4 face needs a 4×12 UV region at unit density on a 16×16 texture. Explicit rectangles and existing JSON retain their Java sampling.
- Java UV units run from 0 to 16 on each axis. On a W×H sprite the source spans in pixels are `abs(u2−u1) × W / 16` and `abs(v2−v1) × H / 16`. On a 32×16 atlas, `[0,0,6,4]` samples 12×4 pixels. For quarter turns exchange these spans when comparing with the width and height of the face. Use transformed edge lengths from `face_width` and `face_height`, especially with `rescale`.
- `pixel_rect` is a **slot-local** pixel envelope. Use its origin with `maps[].slice_name` and the exact layer path. For `review_frame` or `get_sprite_map`, add the slice's canvas origin from creation `slots[slot]` or review `slots[slot].region` once. At fractional edges use the original UVs to judge sampling. Check every intersecting footprint when `has_overlapping_uv` is true, including nested crops.

## Review and correct

Use the returned review arguments after blocking in the materials. Keep `uv_guide_layer` hidden during composite review and publication. After changing geometry, UVs, or `front_facing`, call `update_minecraft_model` on the existing `.aseprite` project to keep all painted slot pixels, append any newly introduced slots, and refresh the hidden `uv_guide_layer` and embedded spec (unused slices stay preserved by default unless `remove_unused_slots=true`).

For an unfamiliar layout, try a checker with one distinct corner and a stripe on a separate temporary layer of a working copy. Inspect a face straight on. Restore the actual artwork for material and Alpha checks. For each critical seam, follow a recognizable mark such as a plank joint across both sampled edges. Use the same corner marker to distinguish reversal from an offset.

**Example (`call_tool` -> `review_minecraft_model`)**:

```json
{"name":"review_minecraft_model","arguments":{"filename":"D:/art/beam.aseprite","uv_overlay":true,"views":["front","front_right_3q","up"]}}
```

| Observation | Correction |
| --- | --- |
| `coplanar_faces` | Inspect the reported same-facing pair on each affected plane. Check intentional tint overlays separately. Remove duplicates, stop a part at its support, or recess a panel. Also inspect near surfaces, penetration, and floating parts visually. |
| `non_square_texels` or elongated checks | Compare `sample_width_px` and `sample_height_px` to face lengths. Correct the rectangle or turn until `texel_density_x` and `texel_density_y` match the intent. |
| `mixed_texel_density` or checks of different sizes | Compare matching materials across slots. Crop proportionally and allow deliberate differences. If checks match but the wood looks coarser, correct the painted grain spacing. |
| `collapsed_uv` or `subpixel_uv` | Inspect zero spans and pixel alignment. Retain deliberate single-color sampling. Align other edges to the actual slot pixel grid, which can use fractional logical units. Multi-slot `subpixel_uv` hints aggregate into one info item after warnings. |
| Reversed mark or broken wrap | Check endpoint order, face turns, and which edge meets the neighbor. For existing blockstates also inspect the variant rotations and `uvlock` in the pack. |
| Missing or unexpectedly translucent face | Check the viewing side, slot source, guide visibility, `alpha`, and `render_layer_mismatch`. Inspect dark and light backgrounds. The preview sorts translucent faces by center depth. |

Default opposite corners show the top and underside. Add `views` for hidden joins or unobstructed interiors: orthographic faces (`north`/`south`/`east`/`west`/`up`/`down`), 3D corners (`*_above`/`*_below`), or gentle front-relative angles (`front`, `front_left_3q`, `front_right_3q` anchored to `front_facing`). For custom angles on deep cabinets or overhangs, pass `custom_views=[{"azimuth": 18, "elevation": 12, "label": "front_3q"}]`. For one isolated view set `include_default_corners=false` with `views` or `custom_views`, optionally `bare=true` and `panel_size`. `review_minecraft_model` defaults to `uv_detail="full"` when `uv_overlay=true` and `"summary"` otherwise. Reuse the same cameras for a revision. Use `save_preview_to` for persistent sheets.

### Bindings and Alpha

A slot samples its matching slice of the visible composite. With a single slot and no match, the canvas is used. Remap with `textures={"glass":{"slice_name":"blue","group":"paint"}}`. A group may sample the whole canvas. For a standalone PNG use `filename` for one slot or `textures={"frame":{"png_path":"D:/art/frame.png"},"glass":{"png_path":"D:/art/glass.png"}}` for separate files. With `model_path`, untouched slots can fall back to pack PNGs.

A sprite with partial Alpha is classified as translucent. Otherwise holes imply cutout and full opacity implies solid. `render_layer` on a binding expresses an expectation for diagnostics. On 26.1+ `force_translucent=true` requests the translucent pass. Check the target release and loader before relying on game rendering.

### Target release

Java `1.21.1` is the default. Check the selected version for element rotation and Alpha behavior.

| Java release | Element rotation | Texture handling |
| --- | --- | --- |
| 1.20.1–1.21.5 | One axis, 0, ±22.5 or ±45 | String sprite IDs |
| [1.21.6](https://www.minecraft.net/en-us/article/minecraft-java-edition-1-21-6)–1.21.10 | One axis, any angle from −45 to 45 | String sprite IDs |
| [1.21.11](https://www.minecraft.net/en-us/article/minecraft-java-edition-1-21-11) | Free angles in X, Y, Z order | String sprite IDs |
| [26.1](https://www.minecraft.net/en-us/article/minecraft-java-edition-26-1)–26.4.1 | Free angles in X, Y, Z order | Per-sprite Alpha selection and optional texture objects |

## Deliver the reviewed assets

Start with `dry_run=true`. Check paths and `changes` for new or modified assets and conflicts. Match the proposed PNG names to the reviewed slices and keep the approved parameters when setting `dry_run=false`. See [publication options](../static-delivery.md#publication-options).

### Existing pack

Review the painted project with both `filename` and the original `model_path`. For example, keep the original cameras and request the UV overlay to check which faces the patch reaches.

**Example (`call_tool` -> `review_minecraft_model`)**:

```json
{"name":"review_minecraft_model","arguments":{"filename":"D:/art/crate.aseprite","model_path":"D:/pack/assets/demo/models/block/crate.json","views":["north","up"],"uv_overlay":true}}
```

- For resolved pack targets use the `export_static_textures` steps in `next`. Keep each edited `slice_names` entry paired with its `filenames` entry in the same output directory. Confirm the intended pack root, especially when a sprite was inherited from another pack.
- For missing PNGs, use the sprite ID to supply the destination manually. For example, `demo:block/oak/trim` goes to `assets/demo/textures/block/oak/trim.png`. Resolve any unbound texture variable before choosing a path.
- Static slice export uses the visible composite. If review used an isolated `group`, prepare that same image in the visible slice and review without isolation before publishing. Preserve existing JSON, blockstates, and sidecars on texture-only work.

### New model

Use the `export_minecraft_model` suggestion from review. Projects with an embedded model spec only need `filename`, `block_id`, and `output_directory` (override `front_facing` or geometry only when needed). The beam example assumes both sprites are painted.

**Example (`call_tool` -> `export_minecraft_model`)**:

```json
{"name":"export_minecraft_model","arguments":{"filename":"D:/art/beam.aseprite","block_id":"demo:beam","output_directory":"D:/mod/src/main/resources","blockstate":"facing","dry_run":true}}
```

One slot writes `<name>.png`, multiple slots write `<name>_<slot>.png`. The first used slot supplies particles. The default blockstate has one variant. Use `blockstate="facing"` for horizontal variants calibrated from `front_facing` (default `"north"`, e.g. set `front_facing="south"` when the authored front faces `+Z`) and check the rotation summary in `rendering_hints`. Preserve any custom multipart, rotation, or UV-lock logic separately.

Check `rendering_hints` for client registration, occlusion, and adjacent glass. Vanilla and Fabric use standard model JSON. Before Java 26.1 use a block with the appropriate layer or register it on the Fabric client. `mod_loader="neoforge"` writes the model's [render_type](https://docs.neoforged.net/docs/1.21.1/resources/client/models/). Check neighbors, collision shapes, and same-material face hiding in the target game or mod.
