# Minecraft Java Edition full cubes and plants

Use [Minecraft pixel art](minecraft-pixel-art.md) for the artwork. Keep `minecraft_version` consistent from review through export. Set the output directory to the resource root containing `assets/` and [preview publication](static-textures.md#publication-options) before writing.

| Target | Workflow |
| --- | --- |
| Opaque full cube with a standard texture net | `create_minecraft_block` → paint the slot groups → `review_minecraft_block` → `export_minecraft_block` |
| Single-block plant or crop | `create_canvas` → draw growth frames → `review_minecraft_plant` → `export_minecraft_plant` |
| Custom faces, glass, non-full shapes, facing variants or an existing JSON model | Use [static block models and UVs](minecraft-models.md). A cube with a custom UV layout belongs here too. |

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
  - Anchor the plant base to the bottom pixel row. Inspect `bottom_gap > 0` on the selected ground. Use binary Alpha for crisp cutouts and check semi-transparent edges against the target version's rendering rules.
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
