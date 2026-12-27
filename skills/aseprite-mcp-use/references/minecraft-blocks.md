# Minecraft Java Edition blocks and plants

Choose the target `minecraft_version` for both review and delivery. Use the resource root containing `assets/` for exports. Refer to [publication options](static-textures.md#publication-options) for comparisons and overwrite policies.

## Choose a block workflow

| Scenario | Single recommended path |
| --- | --- |
| Existing static block model `.json` (edit textures or verify UVs) | `create_minecraft_model(model_path=...)` → `draw_sprite_maps` → `review_minecraft_model(model_path=..., uv_overlay=true)` → `export_static_textures` (keeps existing model JSON and blockstate). |
| New static non-full block, glass, slab, stairs or custom boxes | `create_minecraft_model` → `draw_sprite_maps` → `review_minecraft_model` → `export_minecraft_model`. |
| Opaque full cube (`cube_all`, `orientable`, `cube`, etc.) | `create_minecraft_block` → `draw_sprite_maps` → `review_minecraft_block` → `export_minecraft_block`. |
| Single-block plant or crop (`cross` / `crop` growth stages) | `create_canvas` → `review_minecraft_plant` → `export_minecraft_plant`. |

## Static block models, UV mapping and glass

Use `create_minecraft_model` to initialize a layered `.aseprite` project from a `preset`, custom `elements`, or an existing static Java model `model_path` (with named slot slices, semantic layer groups, optional imported pack PNGs, and a default-hidden `uv_guide` reference layer). Use `review_minecraft_model` for 3D previews, per-slot pixel UV tables (`uv_mappings`), and optional 2D UV wireframe overlays (`uv_overlay=true`). Both tools support square and rectangular static atlas textures.

**Example (`call_tool` -> `create_minecraft_model`)**:

```json
{"name":"create_minecraft_model","arguments":{"filename":"D:/art/pot.aseprite","model_path":"D:/mod/src/main/resources/assets/example/models/block/pot.json"}}
```

**Example (`call_tool` -> `review_minecraft_model`)**:

```json
{"name":"review_minecraft_model","arguments":{"preset":"slab"}}
```

- **Existing static model JSON (`model_path`)**: Resolves `parent` inheritance (including built-in vanilla cube/plant templates when vanilla assets are not unpacked), `#texture` variable chains, and local PNGs under `resource_roots` (or the enclosing pack root inferred from `model_path`). Omit `filename` to preview pack PNGs read-only; pass `filename` to override matching slices while untouched slots fall back to pack PNGs. Pass `uv_overlay=true` to append a 2D per-slot UV wireframe page. Follow `next` to update edited PNGs safely with `export_static_textures` without modifying existing model JSON or blockstates.

**Example (`call_tool` -> `review_minecraft_model`)**:

```json
{"name":"review_minecraft_model","arguments":{"filename":"D:/art/pot.aseprite","model_path":"D:/mod/src/main/resources/assets/example/models/block/pot.json","uv_overlay":true}}
```

- Choose `cube` (default), `slab`, `stairs` or `pane` for one texture named `all`. For `framed_glass`, use `create_minecraft_model(preset="framed_glass")` or draw slices named `frame` and `glass`. The center is a double-sided sheet.
- Each slot samples its matching slice from the visible composite. With one slot and no match, the whole canvas is used. To isolate a top-level group or remap a slice, pass e.g. `textures={"glass":{"slice_name":"blue","group":"paint"}}`. A group can use the whole canvas without a slice. Explicit slice names must exist.
- The default review compares opposite corners over a checkerboard. Append orthographic views with `views`. Compare Alpha on multiple `backgrounds` or persist sheets with `save_preview_to`. Inspect `geometry`, `slots`, `uv_mappings` and `diagnostics`. The renderer sorts translucent faces by center depth. Split intersecting boxes if the draw order looks wrong.

**Example (`call_tool` -> `review_minecraft_model`)**:

```json
{"name":"review_minecraft_model","arguments":{"filename":"D:/art/window.aseprite","preset":"framed_glass","views":["south"],"backgrounds":["checker","dark","light"]}}
```

### Custom geometry

Supply `elements` in place of `preset`. Boxes default to `from=[0,0,0]`, `to=[16,16,16]`, `texture="all"`. Coordinates range from −16 to 32. One zero dimension makes a sheet. Use lowercase slot names with digits, dots, dashes or underscores. The name `particle` is reserved.

`auto_relative` projects by block position to align seams. `auto_size` starts at UV zero and follows local dimensions. `stretch` spans the sprite. Automatic UVs slide into the 0–16 range and cap spans at 16. Override faces with `uv=[u1,v1,u2,v2]`, a slot in `texture`, or clockwise `rotation` of 0, 90, 180 or 270. Reverse UV endpoints to mirror. A null face removes it. Set `cull=false` to disable automatic boundary culling on that face.

**Example (`call_tool` -> `review_minecraft_model`)**:

```json
{"name":"review_minecraft_model","arguments":{"filename":"D:/art/lamp.aseprite","elements":[{"to":[16,3,16],"texture":"base"},{"from":[4,3,4],"to":[12,15,12],"texture":"glass","rotation":{"y":45},"faces":{"north":{"uv":[4,1,12,13],"rotation":90},"down":null}}]}}
```

### Java versions and Alpha

Choose a release from the [offline table](../../../aseprite_mcp/core/minecraft/versions.json). Java `1.21.1` is the default. Set rotation in degrees, e.g. `rotation={"y":22.5}`. The pivot defaults to the box center. Supply `origin` to change it. Optional `rescale` compensates for foreshortening. Leave it off for quarter turns.

| Java release | Element rotation | Texture handling |
| --- | --- | --- |
| 1.20.1–1.21.5 | One axis, 0, ±22.5 or ±45 | String sprite IDs |
| [1.21.6](https://www.minecraft.net/en-us/article/minecraft-java-edition-1-21-6)–1.21.10 | One axis, any angle from −45 to 45 | String sprite IDs |
| [1.21.11](https://www.minecraft.net/en-us/article/minecraft-java-edition-1-21-11) | Free angles in X, Y, Z order | String sprite IDs |
| [26.1](https://www.minecraft.net/en-us/article/minecraft-java-edition-26-1)–26.4.1 | Free angles in X, Y, Z order | Per-sprite Alpha selection and optional texture objects |

Opaque pixels give `solid`, holes give `cutout`, and any partially transparent pixel gives `translucent`. A slot's optional `render_layer` states the expected class for warnings. On Java 26.1+ use `textures={"all":{"force_translucent":true}}` to force a translucent pass even without partial Alpha.

### Publish a model

Follow the review's export step in `next`. Supply `block_id` and `output_directory` and inspect `changes` with `dry_run=true`. Reuse the arguments with `dry_run=false` to publish. Default `overwrite="textures"` protects differing JSON. One slot writes `<name>.png`, multiple slots write `<name>_<slot>.png`. The first used slot supplies particles. For slice-only updates use [static texture export](static-textures.md) with matching filenames and composite.

**Example (`call_tool` -> `export_minecraft_model`)**:

```json
{"name":"export_minecraft_model","arguments":{"filename":"D:/art/window.aseprite","preset":"framed_glass","block_id":"example:window","output_directory":"D:/mod/src/main/resources","dry_run":true}}
```

The default blockstate has one variant. Use `blockstate="facing"` for horizontal variants based on north. Check `rendering_hints` for client registration, occlusion and adjacent glass. Vanilla (default) and Fabric use standard model JSON. Before Java 26.1 use a block with the appropriate layer or register it on the Fabric client. `mod_loader="neoforge"` writes the model's [render_type](https://docs.neoforged.net/docs/1.21.1/resources/client/models/). Block registration, collision shapes and same-material face hiding belong to the game or mod.

## Opaque Full Cubes

Author, preview, and deliver default-orientation opaque full-cube blocks targeting verified Java Edition releases (`1.20.1`–`26.4.1`, default `1.21.1`).

- **Initialize or reuse a compatible layout (`call_tool` -> `create_minecraft_block`)**:
  - Creates a single-frame RGB project with fixed `N×N` slices (`N = face_size`, default `16`) and matching top-level groups (`base`, `shade`, `highlight`, `accents`). Hand-authored single-frame RGB projects with matching dimensions, exact `N×N` slices, and unique top-level groups also work; extra reference layers outside slot groups are excluded from slot sampling.
  - Templates (`columns*N × rows*N`, top-left origin `(0, 0)`):
    - `cube_all` (`N × N`): `all` `(0,0)`
    - `cube_column` (`N × 2N`): `end` `(0,0)`, `side` `(0,1)`
    - `cube_bottom_top` (`N × 3N`): `top` `(0,0)`, `side` `(0,1)`, `bottom` `(0,2)`
    - `orientable` (`2N × 2N`): `top` `(0,0)`, `front` `(0,1)`, `side` `(1,1)`
    - `orientable_with_bottom` (`2N × 3N`): `top` `(0,0)`, `front` `(0,1)`, `side` `(1,1)`, `bottom` `(0,2)`
    - `cube` (`4N × 3N`, south-centered cross): `up` `(1,0)`, `west` `(0,1)`, `south` `(1,1)`, `east` `(2,1)`, `north` `(3,1)`, `down` `(1,2)`

**Example (`call_tool` -> `create_minecraft_block`)**:

```json
{"name":"create_minecraft_block","arguments":{"filename":"D:/art/machine.aseprite","template":"orientable_with_bottom","face_size":16}}
```

Draw inside each matching slot using the complete layer path, such as `["front", "base"]`, and `slice_name="front"`. Inspect `outside_slice` for clipped pixels.

**Example (`draw_sprite_maps`)**:

```json
{"filename":"D:/art/machine.aseprite","maps":[{"layer_name":["front","base"],"slice_name":"front","frame_index":1,"rows":["AA","AB"],"palette":{"A":"#687783","B":"#CCAB70"}}]}
```

- **3D, wall & seam review (`call_tool` -> `review_minecraft_block`)**:
  - Works read-only on a native block project (auto-detecting unambiguous `template`, or validating an explicit `template`) or a single square external `.png` (`cube_all`).
  - Default `overview` shows the unshaded texture net and two opposite 3D diagonal corners covering all six faces (`front`-bearing templates aim the primary upper corner at north `front`).
  - Use `views` for individual faces. Choose `wall_modes` from `tile` for repeats, `array` for a solid wall, and `mixed` for an orientable front surrounded by sides.
  - Use `backgrounds` for comparison, `shading="flat"` for unlit colors, and `seam_preview=true` for aligned edge differences. `save_preview_to` saves the overview. Extra pages use background, purpose and page suffixes.
  - Check diagnostics & metrics before exporting:
    - `warning`: `empty_slot`, `non_opaque` (`alpha < 255`; original alpha is preserved on export), `slot_overflow` (visible pixels inside a slot group spilled outside its `N×N` slice—excluded from slot sampling and reported with `layer_path`, `samples`, `local_samples`). Fix via `review_frame` and `draw_sprite_maps`.
    - `info`: `duplicate_slot`, `tile_seam` (paired edge metrics in `tile_seams`), `edge_seam` (shared physical edges, `reversed` orientation, `local_samples`, and `samples` in `edge_seams`; intentional borders or mortar still emit `info` without blocking).

**Example (`call_tool` -> `review_minecraft_block`)**:

```json
{"name":"review_minecraft_block","arguments":{"filename":"D:/art/machine.aseprite","wall_modes":["tile","array","mixed"],"seam_preview":true}}
```

- **Full resource delivery (`call_tool` -> `export_minecraft_block`)**:
  - Requires a native project, explicit `template`, `block_id` (`<namespace>:<path>`, nested subdirectories allowed), and `output_directory` (mod resource root containing `assets/`).
  - Generates `assets/<ns>/textures/block/<path>.png` (`cube_all`) or `<path>_<slot>.png` (shared faces reuse slots), `models/block/<path>.json` (`parent: "minecraft:block/<template>"`; `cube` writes `"particle": "#south"` by default, or override `particle_slot` with any slot in the template), and `blockstates/<path>.json` (`variants: {"": {"model": "<ns>:block/<path>"}}`).
  - Check `faces`, `textures`, `particle_slot` and `changes` with `dry_run=true`.
  - To update only one modified slot PNG later without touching JSON or unchanged slots, use `export_static_textures` with `block_template` and `slice_names` pointing `output_directory` directly at the texture folder (see [Maintain Existing Textures](static-textures.md)).

**Example (`call_tool` -> `export_minecraft_block`)**:

```json
{"name":"export_minecraft_block","arguments":{"filename":"D:/art/machine.aseprite","template":"orientable_with_bottom","block_id":"example:machines/press","output_directory":"D:/mod/src/main/resources","dry_run":true}}
```

## Single-Block Plants & Crops (Java Edition)

Use this workflow for single-block `cross` and `crop` plants/crops (such as flowers, herbs, saplings, and staged crops) targeting verified Java Edition releases (`1.20.1`–`26.4.1`, default `1.21.1`).

- **Authoring setup**:
  - Use a square canvas (`16x16` or a higher square resolution such as `32x32`). Place growth stages left-to-right across timeline frames and group active stages under a named tag when keeping scratch frames elsewhere; hidden layers are excluded automatically. If stages live in separate layered `.aseprite` files, combine them with `merge_sprites_as_frames` or update frames via `copy_layers_between_sprites` (see [Assemble or Update Layered Timelines](animation-and-spritesheets.md#assemble-or-update-layered-timelines)).
  - Anchor the plant base to the bottom pixel row (`bottom_gap > 0` makes the plant appear elevated above ground). Keep silhouettes crisp without accidental semi-transparent anti-aliasing: Minecraft cutout rendering discards `alpha < 0.1` and draws remaining pixels fully opaque.
- **3D review loop (`call_tool` -> `review_minecraft_plant`)**:
  - Works read-only on a native `.aseprite`/`.ase` project or a single square external `.png`, comparing `cross` and `crop` side by side by default (four views for a single stage; uniform-scale paginated `isometric` sheets for multiple stages).
  - Pass `model_templates` (`["cross"]`, `["crop"]`, or both), `views` (`["isometric", "front", "side", "top"]`), `ground` (`"auto"` -> `cross`=`grass_block`, `crop`=`farmland`; or `"grass_block"`, `"farmland"`, `"dirt"`, `"none"`), `cluster=true` (and optional `cluster_frame_index`, defaulting to the last selected frame), or `resource_root` for unpacked local ground textures (missing textures fail fast).
  - Pass `stage_labels` (e.g., `["Seedling", "Mature"]`) in selection order; omitted labels default to built-in English `Stage 0` / `Frame 1` offline with zero setup. Use `label_font` (local font name or file) and `label_scale` (`0.75–3.0`) to adjust label typography independently of art scale (non-ASCII labels missing glyphs fall back to stage numbers and report `label_warning`). Age ranges appear on the sheet **only when `age_ranges` is explicitly passed**; the receipt field `age_source` reports `"explicit"`, `"inferred"`, or `"none"`.
  - Inspect `diagnostics` before delivering: fix `semi_transparent_pixels` or `empty_frame` warnings with `review_frame` and `draw_sprite_maps`, then follow `next` to carry `minecraft_version`, frame selection, `age_ranges`, and a single chosen `model_template` into export.

Requires an existing square `.aseprite` project with a `"growth"` tag spanning four frames:

**Example (`call_tool` -> `review_minecraft_plant`)**:

```json
{"name": "review_minecraft_plant", "arguments": {"filename": "D:/art/tomato.aseprite", "tag_name": "growth", "age_ranges": [[0, 1], [2, 3], [4, 6], [7, 7]], "cluster": true}}
```

Requires an existing square `.aseprite` project with a `"growth"` tag spanning two stages:

**Example (`call_tool` -> `review_minecraft_plant`)**:

```json
{"name":"review_minecraft_plant","arguments":{"filename":"D:/art/mint.aseprite","tag_name":"growth","stage_labels":["Seedling","Mature"],"model_templates":["cross"],"ground":"farmland","views":["isometric","front","side","top"],"cluster":true}}
```

- **Resource pack delivery (`call_tool` -> `export_minecraft_plant`)**:
  - Requires a native `.aseprite`/`.ase` project (external PNGs are review-only) and a verified Java Edition release (`1.20.1`–`26.4.1`). Atomically publishes `assets/<namespace>/{textures/block,models/block,blockstates}/` from `<namespace>:<path>` and leaves `pack.mcmeta` untouched.
  - Pass at most one of `frame_index` or `tag_name` (omitting both uses the full timeline). Stages are always read left-to-right regardless of tag playback direction or frame durations. Multiple frames—or explicit `age_ranges`—write `_stage0..N` assets and `growth_property` blockstate variants (default `"age"`); `age_ranges` must match the selected frame count with non-negative, contiguous, non-overlapping `[start, end]` spans.
  - Check `changes` and `diagnostics` before publishing. Exports preserve semi-transparent pixels and leave older stage files in place.

Requires an existing square `.aseprite` project with a `"growth"` tag spanning four frames:

**Example (`call_tool` -> `export_minecraft_plant`)**:

```json
{"name": "export_minecraft_plant", "arguments": {"filename": "D:/art/tomato.aseprite", "model_template": "crop", "block_id": "example:crops/tomato", "output_directory": "D:/mod/src/main/resources", "tag_name": "growth", "age_ranges": [[0, 1], [2, 3], [4, 6], [7, 7]], "minecraft_version": "1.21.1", "dry_run": true}}
```
