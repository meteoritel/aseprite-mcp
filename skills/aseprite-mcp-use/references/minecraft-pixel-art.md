# Minecraft pixel art

Use these decisions for Minecraft artwork across asset types, including textures drawn without a model. Follow the requested pack style, resolution and existing artwork. The defaults below aim for a vanilla-like read.

## Calibrate at the size players see

- Identify the use, visible silhouette, main material and focal feature. For a revision, sample the neighboring assets or unaffected parts first. Keep the reference's material colors separate from screenshot lighting, shader bloom and cast shadows.
- Match the pack's pixel scale. A 16×16 item and 16 pixels across a block are useful vanilla starting points. Keep skins, equipment, paintings, GUI sprites and animated frames on their actual templates. On a higher-resolution pack, compare the widths of grains, mortar and highlights relative to the object.
- When a matching local reference is available, compare at 1×. Choose backgrounds for the destination. Use `get_color_stats` on the relevant region for visible colors and `get_palette` for the stored palette. Open source PNGs read-only.

**Example (`review_contact_sheet`)**:

```json
{"filenames":["D:/art/chisel.aseprite","D:/art/pack_tool.png"],"scale":1,"backgrounds":["mc_slot","mc_hud"]}
```

## Build connected color shapes

1. Sketch with midtones. Preserve the gaps that distinguish a fork, handle or leaf cluster. For a solid texture, establish the large pattern and quiet areas first. Check tile repeats while the pattern is still easy to move.
2. Establish light and shadow shapes per material. Try a shadow and a highlight around the midtone, then add steps where they make a visible turn or material boundary clearer. Shift hue or saturation deliberately. `generate_color_ramp` supplies candidates from dark to light. Compare the result in grayscale before adding a brighter accent.
3. Draw contiguous clusters with `draw_sprite_maps`. Use `draw_geometry` for broad shapes where helpful. Build grain, facets or folds by varying the size, direction and spacing of clusters. Place contact shadows at recesses and joins. Keep chips, glints and fasteners selective.
4. Use existing layer roles. In generated block projects keep `[slot,"base"]`, `shade`, `highlight` and `accents` inside each slot group. On a free canvas, separate materials that need independent recoloring. For a wood handle with a metal head, target only the handle layer with `recolor_by_luminance` and its wood ramp. Preserve the grid and Alpha of unchanged regions in local edits.

**Example (`generate_color_ramp`)**:

```json
{"base_color":"#97613E","steps":5,"tone_mode":"cool_shadow","hue_shift_degrees":12}
```

### Material cues

| Material | Place the pixels | What to look for |
| --- | --- | --- |
| Wood | Run interrupted grain along each board. Bring growth rings or cut fibers onto exposed ends. | Board widths and grain spacing stay coherent through corners. Long surfaces contain more grain repetitions. |
| Stone, brick, ore | Group angular planes, darken selected internal cracks and catch light on a few lips. Cluster ore inside the host rock. | Break up repeated diagonal cracks and continuous high-contrast seams unless the bond calls for them. |
| Soil, moss, foliage | Build irregular masses above a darker underlayer. Concentrate moss in damp recesses and carry it around selected edges. | Keep some uninterrupted base material. Leaf gaps and the outer silhouette should survive at native size. |
| Metal, painted hardware | Put a sharp light step against a darker facet. Restrict wear to exposed edges, corners and handles. | A bright border on every edge competes with the focal highlight. |
| Cloth, fur, leather | Shape broad folds with softer contrast, turning clusters along the form. Break selected edges with tufts or a seam. | Vary fold widths. Parallel outlines around every fold flatten the material. |
| Glass, crystal, luminous details | Separate the frame, interior and reflected highlights. Use facet changes on crystal and leave clear passages through glass. | Check the intended Alpha on light and dark. Keep the frame readable around a bright core. Actual emission depends on the target renderer. |

### Adapt the lighting and review to the asset

| Use | Draw and inspect |
| --- | --- |
| [Full cubes and repeating surfaces](minecraft-blocks.md#opaque-full-cubes) | Keep directional shading restrained under game lighting. Start with a repeated wall or `review_frame(tile_preview=true)` on **one tile**. Scan for stripes and recurring bright spots. Use `edge_seams` for physical joins between faces and `tile_seams` for opposite edges of a repeat. |
| [Static models](minecraft-models.md) | Put the main motif on the broad face. Carry material and selected landmarks over edges. Use cut material, a broken rim or a single quiet color on thin strips. Check backs, undersides and inset walls from the views that reveal them. |
| [Items and equipment icons](minecraft-textures.md) | Try upper-left light, a darker colored contour with varied value, and enough breathing room for the silhouette. Long tools may reach the corners. Compare the set over `mc_slot_frame` and `mc_hud`. |
| [Plants and crops](minecraft-blocks.md#single-block-plants--crops-java-edition) | Anchor roots, reserve gaps between stems and group leaves. Distinguish stages by silhouette and mass. Check a cluster for floating tips, dense intersections and repetitive spacing. |
| Skins, entities and worn layers | Keep template locations, mirrored regions and outer-layer transparency. Match landmarks across joints and wrap shading around the volume. Inspect the intended poses on the target model when available. |
| [GUI sprites](minecraft-textures.md#mc-gui-authoring--multi-background-preview), text and paintings | Protect readable negative space. Keep symbol weight and state contrast clear at native size. For resizable widgets, place corner details outside the stretch center and compare narrow and wide sizes. For paintings, check large value masses at wall-view distance. |
| Particles, effects and [animated strips](animation-and-spritesheets.md) | Choose hard cutouts or intentional soft Alpha. Hold the anchor, palette and pixel scale steady. Compare ordered frames at 1×, then check the last-to-first transition in motion. For repeating fluids check spatial seams independently of timing. |

## Diagnose the visible problem

Pick only checks relevant to the edit. See [pixel art craft](pixel-art-craft.md) for contour, banding, pillow shading, outline metrics and local repair.

- **The shape disappears at 1×.** Use `review_frame` with `thumbnail_sizes=["native"]` and `diagnostic_views=["silhouette","grayscale"]`. Use grayscale for opaque tiles whose silhouette is a filled rectangle. Restore the gap or separate large values before adding texture.
- **A surface looks speckled.** Merge stray pixels into a few related shapes. Keep purposeful isolated glints, buds and chips. Limit dithering to transitions that read better at native size. A per-pixel random pass tends to drown out small motifs.
- **A few details appear much finer than the rest.** Check for mixed pixel sizes introduced by enlarging a sprite and drawing only local details at the new resolution. For 3D faces, inspect [the UV footprint](minecraft-models.md#read-the-face-table) before repainting.
- **A cutout has a halo or missing parts.** Inspect `alpha` and `components` on the intended composite. Remove accidental partial Alpha from hard cutouts. Preserve deliberate glass, smoke and glow transitions. Check whether the target uses a channel for tinting.
- **One patch changed other faces.** Find the affected slice and all UV footprints intersecting the patch. Correct the shared artwork or allocate independent space when the model is editable.

For a layered project at frame 1, sample the visible composite. Set `region` to one slice's canvas bounds when the canvas contains several assets.

**Example (`call_tool` -> `inspect_pixel_quality`)**:

```json
{"name":"inspect_pixel_quality","arguments":{"filename":"D:/art/chisel.aseprite","frame_index":1,"checks":["alpha","components","isolated","luminance"]}}
```

Use metrics to find pixels to inspect. Decide from the art at its target size. For visual examples of vanilla style and common shading artifacts, see the [Blockbench Minecraft Style Guide](https://blockbench.net/wiki/guides/minecraft-style-guide/).
