# Minecraft Java Edition Textures, Blocks, Plants and GUI

Consult this reference when authoring Minecraft Java Edition item/block textures, opaque full cubes, armor/equipment sets, animated strips, single-block `cross`/`crop` plants, or HUD/GUI panels, and when updating existing static PNGs or assembling layered timelines. For general pixel craft, 1× defect diagnosis, and seamless tile checks, see [Pixel Art Craft](pixel-art-craft.md); for general animation authoring and QA, see [Animation & Spritesheets](animation-and-spritesheets.md).

## Disambiguate Deliverable Scope First

When a request asks for a **Minecraft armor or equipment set**, confirm which resource-pack artifact is needed before initializing the canvas:

- **Inventory item icons (`16x16`)**: `textures/item/<piece>.png` (helmet, chestplate, leggings, boots icons displayed in hotbar/inventory).
- **Worn entity armor maps (`64x32`)**: `textures/models/armor/<name>_layer_1.png` (helmet, chestplate, boots) and `<name>_layer_2.png` (leggings) UV-mapped onto the player armor model.

## JAPPA Style & Resolution Guidelines

### `16x16` Item Icons & Standard Blocks

- **Vanilla 1× side-by-side calibration**: Compare against a same-version, same-use vanilla texture at `scale=1` over `mc_hud` and `mc_slot` backgrounds to check silhouette footprint, major value shapes, and contrast against neighboring pack assets.

Requires an existing item `.aseprite` project and vanilla reference PNG:

**Example (`review_contact_sheet`)**:

```json
{"filenames": ["D:/art/item.aseprite", "D:/art/vanilla_ref.png"], "scale": 1, "backgrounds": ["mc_hud", "mc_slot"]}
```

- **Soft color density reference**: Start with roughly up to 8 visible colors for a standalone `16x16` item icon, up to 16 for a standard block face, or 16–28 for a `32x32` asset. Confirm each color separates two planes at 1×.
- **Margins & lighting**: Leave 1–2px transparent breathing room around `16x16` item icons unless the item deliberately extends to corners (e.g., long swords/tools). Anchor primary icon light from top-left and apply selective colored outlines (darker/cooler than adjacent fill) instead of uniform heavy `#000000` borders.
- **Material cues**:
  - **Fur / plush / cloth**: Break rigid straight contour runs with 1px stepped notches and soft cool-tinted shadow transitions (`generate_color_ramp` with default `tone_mode="cool_shadow"`).
  - **Metal / gem / glass**: Use crisp specular highlights and higher value contrast between midtone and highlight steps.
  - **Wood / stone**: Follow directional grain clusters; reserve Bayer dithering (`apply_dither_pattern`) for larger surfaces or tightly scoped regions so small icons stay crisp.

### `32x32+` Textures & GUI Surfaces

- Block broad silhouettes and borders with `draw_geometry` (polygon or path) or `draw_bevel_panel`, add gradients/dither for surface variation, and finish edges with localized `draw_sprite_maps` edits.

## Single-Canvas Item/Armor Set Workflow (Slices + `layer_groups`)

Author multi-piece `16x16` sets on **one stacked canvas** (`16x64` or `64x16`) so palette harmony, outline weight, and piece proportions match directly:

1. **Init with isolated per-piece groups**: Call `create_canvas` (`width=16, height=64`, absolute path or workspace-relative path when `ASEPRITE_MCP_WORKSPACE` is configured) with one `layer_groups` entry per piece (`helmet`, `chestplate`, `leggings`, `boots`, each containing `["base", "shade", "highlight", "accents", "outline"]`) and an optional stored `palette`.

Creates a new `16x64` grouped armor-set project:

**Example (`create_canvas`)**:

```json
{"width": 16, "height": 64, "filename": "D:/art/cat_set.aseprite", "layer_groups": [{"name": "helmet", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "chestplate", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "leggings", "layers": ["base", "shade", "highlight", "accents", "outline"]}, {"name": "boots", "layers": ["base", "shade", "highlight", "accents", "outline"]}], "palette": ["#1E1428", "#6DC2CA", "#DEEED6"]}
```

2. **Draw with slice offsets or `slice_name`**: Target explicit group paths (`["chestplate", "base"]`) with `y` offsets (`0`, `16`, `32`, `48` for `16x64`), or define named slices first (Step 3) and pass `slice_name` to `draw_sprite_maps` (`maps[].slice_name`), `draw_geometry`, `outline_cel`, and `drop_shadow` to work in slice-local coordinates and clip edits inside each `16x16` cell. Keep layer FX scoped to single-piece group layers so neighboring slices stay untouched.
3. **Define named slices**: Run `call_tool` -> `create_slice` for each region (`cat_helmet` at `y=0`, `cat_chestplate` at `y=16`, `cat_leggings` at `y=32`, `cat_boots` at `y=48`, each `16x16`).
4. **Compare whole canvas & side-by-side slices**: Run `review_frame` (`frame_index=1`, `grid_mode="none"`) on the full `16x64` sheet, or compare slices side-by-side with `review_contact_sheet` (`filename`, `slice_names`, `backgrounds=["mc_hud", "mc_slot", "mc_dark", "checker"]`).
5. **Batch deliver or split a variant project**: Run `call_tool` -> `export_slices_to_minecraft` on the single-frame project (default `emit_mcmeta="always"` emits `<slice>.png` and empty `{}` `<slice>.png.mcmeta` per slice; pass `emit_mcmeta="auto"` to omit empty sidecars for static PNGs and reject conflicting animation metadata). Under `png_encoding`, each slice PNG is encoded independently; `"indexed"` fails atomically without publishing any slice when any slice exceeds 256 distinct RGBA entries. To extract one chosen slice and layer group into a standalone editable `.aseprite` project (keeping the full slice frame, transparent padding, layers, and palette), use `call_tool` -> `export_slice_project`.

Requires an existing single-frame `.aseprite` project with the named slices defined:

**Example (`call_tool` -> `export_slices_to_minecraft`)**:

```json
{"name": "export_slices_to_minecraft", "arguments": {"filename": "D:/art/cat_set.aseprite", "output_directory": "D:/pack/assets/example/textures/item", "slice_names": ["cat_helmet", "cat_chestplate", "cat_leggings", "cat_boots"]}}
```

## MC GUI Authoring & Multi-Background Preview

- **Author MC slots & frames**:
  - Pass `width` and `height` to `call_tool` -> `draw_bevel_panel`, such as `width=18, height=18` for a slot. Use `preset="mc_slot"` for `#8B8B8B` fill, `#373737` top-left bevel, and `#FFFFFF` bottom-right bevel; `preset="mc_panel"` for a `#C6C6C6` panel with a `cut_1px` `#000000` border and 2px bevel; or `preset="mc_button"` for a button.
  - For custom reusable UI textures, mark center stretch bounds with `create_slice` + `set_slice_center` and render arbitrary panel dimensions via `call_tool` -> `draw_nine_slice_panel`.
- **Preview presets**:
  - `mc_hud`: Dark HUD panel background (`#303034`).
  - `mc_slot`: Standard inventory slot gray (`#8B8B8B`).
  - `mc_dark`: Deep dark background (`#0E161C`).

Requires an existing item `.aseprite` project with frame 1:

**Example (`review_frame`)**:

```json
{"filename": "D:/art/item.aseprite", "frame_index": 1, "backgrounds": ["mc_dark", "mc_slot", "light", "checker"], "preview_scale": "auto", "thumbnail_sizes": ["native", 32], "grid_mode": "none"}
```

## Minecraft-Specific Asset Checks

- **Connected textures (CTM)**: Beyond single-tile `tile_preview=true` and `checks=["seams"]` (see [Pixel Art Craft](pixel-art-craft.md)), assemble actual configured tiles in an editable proof to verify isolated, horizontal, vertical, and supported corner joins.
- **Entity UVs & worn armor**: Verify texel density and face orientation on the target model. Re-check every face sharing UV coordinates after localized edits, and inspect all six viewing directions—the top-left of a flat UV sheet is not the universal light direction for every 3D face.
- **Animated blocks & fluids**: Check `still` and `flowing` variants at their respective display scales for flow direction, speed, and loop wrap-around (see [Animation & Spritesheets](animation-and-spritesheets.md)), and confirm playback order/timing in-game.

## Java Edition Delivery Rules

Choose the delivery tool by artifact scope and `output_directory` boundary:

| Deliverable | Tool (`call_tool`) | `output_directory` / target | Sidecars, JSON & safety |
| --- | --- | --- | --- |
| **Update static PNGs only** (frames, slices, or block slots) | `export_static_textures` | Texture folder itself (e.g., `.../textures/block`) | Preserves models, blockstates, and valid non-animation `.png.mcmeta`; `dry_run` + `overwrite` (`"none"` default) |
| **Opaque full cube** (6-face model + default blockstate + PNGs) | `export_minecraft_block` | Mod resource root containing `assets/` | Writes slot PNGs, `models/block/`, `blockstates/`; `dry_run` + `overwrite` (`"textures"` default) |
| **Single-block plant/crop** (`cross`/`crop` stages + models + blockstate) | `export_minecraft_plant` | Mod resource root containing `assets/` | Writes stage PNGs, `models/block/`, `blockstates/`; `dry_run` + `overwrite` (`"textures"` default) |
| **Single static PNG or looping animated strip** | `export_minecraft_texture` | Target `.png` (`output_filename`) | Writes `.png.mcmeta` (`tick` timing, 50ms multiple) for strips or when `emit_mcmeta="always"` |
| **Flat static slice set** | `export_slices_to_minecraft` | Texture folder itself | Writes `<slice>.png` + `{}` `.png.mcmeta` (`emit_mcmeta="always"` default; `"auto"` omits empty sidecars) |
| **1.20.2+ nine-slice GUI sprite** | `export_minecraft_gui_sprites` | `textures/gui/sprites` root | Writes `<resource_path>.png` + `gui.scaling` `.png.mcmeta` |

- **Single static or animated texture (`export_minecraft_texture`)**:
  - `frame_index` selects a single frame and `tag_name` selects a tag; pass at most one of these to choose a subset (omitting both selects the full timeline).
  - A single selected frame produces a canvas-sized `.png`; pass `emit_mcmeta="always"` to also write an empty `{}` `.png.mcmeta` sidecar.
  - Multiple selected frames produce an unpadded vertical strip with `.png.mcmeta` using 0-based strip indices and exact game ticks. Set `duration_ms` to a positive multiple of 50 using `call_tool` -> `set_frame_durations` or the core `set_frame_duration_all` tool.
  - For `png_encoding` (`default` / `auto` / `indexed`, see [SKILL.md](../SKILL.md)), animated strips choose one shared palette for the entire strip after frame layout and `.png.mcmeta` timing are fixed.
- **Mod icons / documentation renders**: Use `export_frame` (e.g., `scale=4`) or `export_sprite` rather than `export_minecraft_texture`.

### Vanilla GUI Sprite Delivery (Java Edition 1.20.2+)

Java Edition **1.20.2** introduced individual vanilla GUI sprites under `assets/<namespace>/textures/gui/sprites/` and `gui.scaling` in the adjacent `<sprite>.png.mcmeta`. Use the target version's sprite path and scaling dimensions for vanilla replacements. For older versions, follow the target version's GUI texture layout. [1.20.2 resource pack changes](https://minecraft.wiki/w/Java_Edition_1.20.2) · [Vanilla 1.20.2 button metadata](https://raw.githubusercontent.com/InventivetalentDev/minecraft-assets/1.20.2/assets/minecraft/textures/gui/sprites/widget/button.png.mcmeta)

For a 1× nine-slice GUI sprite, author the slice at the target sprite's logical size and set its slice-relative center with `set_slice_center`. Discover `export_minecraft_gui_sprites` and pass the GUI sprite root as `output_directory`. Supply each exact `slice_name` and its lowercase `resource_path` such as `widget/button`. The tool writes each PNG and its adjacent `.png.mcmeta` with `gui.scaling` set to `nine_slice`. `png_encoding` works per sprite and never changes the scaling metadata. Use `export_slices_to_minecraft` for flat lowercase static textures with empty sidecars.

## Opaque Full Cubes

Author, preview, and deliver default-orientation opaque full-cube blocks targeting verified Java Edition releases (`1.20.1`–`1.21.5`, default `1.21.1`).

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

- **Draw in slot-local coordinates (`slice_name`)**:
  - Target complete group paths such as `["front", "base"]`. Pass `slice_name` on each `draw_sprite_maps` entry, or at the call level on `draw_geometry`, `outline_cel`, and `drop_shadow`, to set `(0, 0)` to that slice's top-left corner and clip writes to the `N×N` slice (check `outside_slice` in receipts).
  - Pixel/shape tools (`draw_pixels_at`, `draw_ellipse_at`, `draw_line_at`, `draw_rectangle_at`, `apply_gradient_rect`, `apply_dither_*`) and `outline_native` do not accept `slice_name` and operate in canvas-global coordinates.

**Example (`draw_sprite_maps`)**:

```json
{"filename":"D:/art/machine.aseprite","maps":[{"layer_name":["front","base"],"slice_name":"front","frame_index":1,"rows":["AA","AB"],"palette":{"A":"#687783","B":"#CCAB70"}}]}
```

- **3D, wall & seam review (`call_tool` -> `review_minecraft_block`)**:
  - Works read-only on a native block project (auto-detecting unambiguous `template`, or validating an explicit `template`) or a single square external `.png` (`cube_all`).
  - Default `overview` shows the unshaded texture net and two opposite 3D diagonal corners covering all six faces (`front`-bearing templates aim the primary upper corner at north `front`).
  - Optional views & styling: `views` (orthographic faces from `up`, `down`, `north`, `south`, `east`, `west`), `wall_modes` (`"tile"` per-slot 3×3 repeat + 1× thumbnail; `"array"` 3×3×1 default-facing solid wall; `"mixed"` simulated `front` surrounded by `side` for `orientable`/`orientable_with_bottom` only, labeled `Simulated Layout`), `shading` (`"minecraft"` default directional lighting vs `"flat"`), `background` (`"dark"`, `"light"`, `"checker"`), `seam_preview=true` (dedicated `seams` sheet with per-slot left/right and top/bottom wraps plus aligned shared cube edge strips), `label_font`, `label_scale`, and `save_preview_to` (writes overview to the given path and extra pages to `-views`, `-wall-tile`, `-wall-array`, `-wall-mixed`, `-seams`, `-pageN`).
  - Check diagnostics & metrics before exporting:
    - `warning`: `empty_slot`, `non_opaque` (`alpha < 255`; original alpha is preserved on export), `slot_overflow` (visible pixels inside a slot group spilled outside its `N×N` slice—excluded from slot sampling and reported with `layer_path`, `samples`, `local_samples`). Fix via `review_frame` and `draw_sprite_maps`.
    - `info`: `duplicate_slot`, `tile_seam` (paired edge metrics in `tile_seams`), `edge_seam` (shared physical edges, `reversed` orientation, `local_samples`, and `samples` in `edge_seams`; intentional borders or mortar still emit `info` without blocking).

**Example (`call_tool` -> `review_minecraft_block`)**:

```json
{"name":"review_minecraft_block","arguments":{"filename":"D:/art/machine.aseprite","wall_modes":["tile","array","mixed"],"seam_preview":true}}
```

- **Full resource delivery (`call_tool` -> `export_minecraft_block`)**:
  - Requires a native project, explicit `template`, `block_id` (`<namespace>:<path>`, nested subdirectories allowed), and `output_directory` (mod resource root containing `assets/`). Never creates `pack.mcmeta`, renders previews, or accepts `png_encoding`.
  - Generates `assets/<ns>/textures/block/<path>.png` (`cube_all`) or `<path>_<slot>.png` (shared faces reuse slots), `models/block/<path>.json` (`parent: "minecraft:block/<template>"`; `cube` writes `"particle": "#south"` by default, or override `particle_slot` with any slot in the template), and `blockstates/<path>.json` (`variants: {"": {"model": "<ns>:block/<path>"}}`).
  - Run `dry_run=true` first and review `faces`, `textures`, `particle_slot`, and `changes` before publishing (`dry_run=false`). Default `overwrite="textures"` updates differing PNGs while protecting differing JSON; pass `overwrite="all"` only after checking differing definitions.
  - To update only one modified slot PNG later without touching JSON or unchanged slots, use `export_static_textures` with `block_template` and `slice_names` pointing `output_directory` directly at the texture folder (see [Maintain Existing Textures](#maintain-existing-textures)).

**Example (`call_tool` -> `export_minecraft_block`)**:

```json
{"name":"export_minecraft_block","arguments":{"filename":"D:/art/machine.aseprite","template":"orientable_with_bottom","block_id":"example:machines/press","output_directory":"D:/mod/src/main/resources","dry_run":true}}
```

## Single-Block Plants & Crops (Java Edition)

Use this workflow for single-block `cross` and `crop` plants/crops (such as flowers, herbs, saplings, and staged crops) targeting verified Java Edition releases (`1.20.1`–`1.21.5`, default `1.21.1`).

- **Authoring setup**:
  - Use a square canvas (`16x16` or a higher square resolution such as `32x32`). Place growth stages left-to-right across timeline frames and group active stages under a named tag when keeping scratch frames elsewhere; hidden layers are excluded automatically. If stages live in separate layered `.aseprite` files, combine them with `merge_sprites_as_frames` or update frames via `copy_layers_between_sprites` (see [Assemble or Update Layered Timelines](#assemble-or-update-layered-timelines)).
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
  - Requires a native `.aseprite`/`.ase` project (external PNGs are review-only) and a verified Java Edition release (`1.20.1`–`1.21.5`). Atomically publishes `assets/<namespace>/{textures/block,models/block,blockstates}/` from `<namespace>:<path>` without creating or modifying `pack.mcmeta`, rendering preview images, or accepting `png_encoding`.
  - Pass at most one of `frame_index` or `tag_name` (omitting both uses the full timeline). Stages are always read left-to-right regardless of tag playback direction or frame durations. Multiple frames—or explicit `age_ranges`—write `_stage0..N` assets and `growth_property` blockstate variants (default `"age"`); `age_ranges` must match the selected frame count with non-negative, contiguous, non-overlapping `[start, end]` spans.
  - Preview with `dry_run=true` first and inspect `changes` before setting `dry_run=false`. Default `overwrite="textures"` updates differing PNGs, preserves valid non-animation `.png.mcmeta` sidecars, and **aborts the batch** when any target model or blockstate JSON differs (for example switching a growth block to a single default variant or overwriting custom models) until `overwrite="all"` is explicitly passed. Existing `.png.mcmeta` sidecars containing `animation` or invalid syntax abort export. Previous stage files remain in place. Semi-transparent pixels are preserved verbatim in exported PNGs and reported as non-blocking `diagnostics`.

Requires an existing square `.aseprite` project with a `"growth"` tag spanning four frames:

**Example (`call_tool` -> `export_minecraft_plant`)**:

```json
{"name": "export_minecraft_plant", "arguments": {"filename": "D:/art/tomato.aseprite", "model_template": "crop", "block_id": "example:crops/tomato", "output_directory": "D:/mod/src/main/resources", "tag_name": "growth", "age_ranges": [[0, 1], [2, 3], [4, 6], [7, 7]], "minecraft_version": "1.21.1", "dry_run": true}}
```

## Maintain Existing Textures

Use `export_static_textures` when only static PNGs should be written while existing models, blockstates, and valid non-animation `.png.mcmeta` sidecars remain untouched. Pass the **texture folder itself** as `output_directory` (not the mod resource root). Does not accept `png_encoding`.

**Example (`call_tool` -> `export_static_textures`)**:

```json
{"name":"export_static_textures","arguments":{"filename":"D:/art/mint.aseprite","tag_name":"growth","filename_pattern":"mint_stage_{stage_index}.png","output_directory":"D:/mod/src/main/resources/assets/example/textures/block","dry_run":true,"overwrite":"textures"}}
```

- **Selectors & padding**: Frame selectors (`frame_index`, ordered `frame_indices`, `tag_name`, or omit all for the full timeline) are mutually exclusive with `slice_names` and `block_template`. Timeline and tag order ignore playback direction and frame durations; frame mode preserves full canvas size and transparent padding. For a single-frame atlas, `slice_names` crops the visible canvas at each fixed slice rect. For a block, pass `block_template` (cannot be combined with frame selectors) to sample only matching slot groups and emit block diagnostics, adding `slice_names` to update only a subset of slots.
- **Target naming (`filename_pattern` vs `filenames`, mutually exclusive)**: `{stem}` works in all modes; `{frame_index}` (1-based) and `{stage_index}` (0-based within the current selection, supporting integer specs like `{stage_index:02d}`) apply only to frame modes; `{slice_name}` applies only to `slice_names` / `block_template` modes. Each target must be a single leaf `.png` filename with no duplicate destinations. When updating only a single mature frame (e.g. `frame_index=4`), its selected `stage_index` resets to `0`, so pass `filenames` with its exact target filename (such as `["purrmint_stage_3.png"]`). Note also that block textures whose resource stem differs from the `.aseprite` filename need explicit `filename_pattern` (e.g. `"press_{slice_name}.png"`) or `filenames`.
- **Shared `dry_run` & `overwrite` contract** (`export_static_textures`, `export_minecraft_plant`, `export_minecraft_block`):
  - Always inspect `changes` (`created`, `unchanged`, `modified`, `conflict`) under `dry_run=true` before running `dry_run=false`.
  - `overwrite="none"` (default for `export_static_textures`) protects differing PNGs and JSONs; `"textures"` (default for `export_minecraft_block` and `export_minecraft_plant`) allows updating differing PNGs while protecting differing JSON; `"all"` also allows replacing differing planned JSON definitions.
  - Comparisons use decoded RGBA pixels and parsed JSON structure so identical content keeps its original bytes (`"unchanged"`). Any conflict, path error, or damaged/`animation` `.png.mcmeta` aborts the entire batch without writing.

### Assemble or Update Layered Timelines

- **Merge ordered projects (`call_tool` -> `merge_sprites_as_frames`)**:
  - Creates a new editable RGB project (`overwrite=false` default; sets the merged file as active) from ordered equal-sized RGB `.aseprite`/`.ase` projects, optionally adding a forward `tag_name` across the timeline.
  - Pass `frame_index` on every multi-frame source entry (1-frame sources default to `1`). Tilemaps and conflicting sibling layer order or layer properties (visibility, opacity, blend mode) fail before writing.
  - Combines full layer paths, preserves nested groups, frame durations, cel positions, and genuine missing layers/cels (`missing_layer` / `missing_cel`) without backfilling adjacent frames, and verifies composite pixel equivalence per frame before saving. `palette_policy="strict"` (default) requires matching stored palettes; `"first"` adopts the first source palette while preserving RGB pixels.

**Example (`call_tool` -> `merge_sprites_as_frames`)**:

```json
{"name":"merge_sprites_as_frames","arguments":{"sources":[{"filename":"D:/art/sprout.aseprite"},{"filename":"D:/art/bloom.aseprite","frame_index":2}],"filename":"D:/art/mint.aseprite","tag_name":"growth"}}
```

- **Mapped frame copy into an existing project (`call_tool` -> `copy_layers_between_sprites`)**:
  - Pass `source_frame_indices` and/or `target_start_frame` (1-based, defaults to `1`) for **mapped mode**, transferring only the selected layers and mapped target frames while leaving other frames, layers, and target frame durations untouched.
  - `create_missing_frames` (default `true`) only extends the target timeline when the mapped range passes its end (`false` fails fast).
  - `missing_layer` (source layer absent) and `missing_cel` (source layer exists, cel absent on that frame) default to `"preserve"`; `"clear"` deletes occupied target cels at those mapped positions and **requires `replace=true`**; `"error"` rejects the batch before editing. With `replace=false`, occupied target cels are skipped (`"occupied"`), filling empty frames only. Creating a missing nested leaf layer requires its target parent group to already exist.
  - Omitting both `source_frame_indices` and `target_start_frame` runs legacy whole-layer same-frame-number copying (`missing_layer`/`missing_cel` must remain `"preserve"`, and `replace=true` clears entire corresponding target layers).

**Example (`call_tool` -> `copy_layers_between_sprites`)**:

```json
{"name":"copy_layers_between_sprites","arguments":{"source_filename":"D:/art/sprout.aseprite","target_filename":"D:/art/mint.aseprite","layer_names":[["stem"],["flowers"]],"source_frame_indices":[1],"target_start_frame":1,"missing_layer":"clear","missing_cel":"clear"}}
```
