# Minecraft pixel art

Use this guide alongside [Pixel Art Craft](../pixel-art-craft.md) whenever drawing or critiquing Minecraft artwork, including textures authored without a model. Follow [Pixel Art Craft](../pixel-art-craft.md) for semantic layer stacks, material group isolation, shading ramps, 1× visual gates, and `inspect_pixel_quality` metrics; apply the rules below for Minecraft-specific style, material cues, lighting, and visual checks. Follow the requested pack style, resolution, and existing artwork—the defaults below target a vanilla-like read.

## Calibrate to pack scale and vanilla reference

- Identify the asset's use, visible silhouette, primary material, and focal feature. For a revision, sample neighboring assets or unaffected regions first. Keep material colors separate from screenshot lighting, shader bloom, and cast shadows.
- Match the pack's pixel scale. A 16×16 item and 16 pixels across a block are vanilla starting points; keep skins, worn equipment, paintings, GUI sprites, and animated frames on their actual templates. On higher-resolution packs, scale grain widths, mortar joints, and highlight strokes proportionally to the object.
- When a local pack reference exists, compare at 1× over Minecraft destination backgrounds (`mc_slot`, `mc_hud`, `mc_slot_frame`, `mc_dark`). Open source PNGs read-only and inspect visible colors with `get_color_stats` or stored palettes with `get_palette`.

**Example (`review_contact_sheet`)**:

```json
{"filenames":["D:/art/chisel.aseprite","D:/art/pack_tool.png"],"scale":1,"backgrounds":["mc_slot","mc_hud"]}
```

## Material cues

| Material | Place the pixels | What to look for |
| --- | --- | --- |
| Wood | Run interrupted grain along each board. Bring growth rings or cut fibers onto exposed ends. | Board widths and grain spacing stay coherent through corners. Long surfaces contain more grain repetitions. |
| Stone, brick, ore | Group angular planes, darken selected internal cracks, and catch light on a few lips. Cluster ore inside the host rock. | Break up repeated diagonal cracks and continuous high-contrast seams unless the bond calls for them. |
| Soil, moss, foliage | Build irregular masses above a darker underlayer. Concentrate moss in damp recesses and carry it around selected edges. | Keep some uninterrupted base material. Leaf gaps and the outer silhouette should survive at native size. |
| Metal, painted hardware | Put a sharp light step against a darker facet. Restrict wear to exposed edges, corners, and handles. | A bright border on every edge competes with the focal highlight. |
| Cloth, fur, leather | Shape broad folds with softer contrast, turning clusters along the form. Break selected edges with tufts or a seam. | Vary fold widths. Parallel outlines around every fold flatten the material. |
| Glass, crystal, luminous details | Separate the frame, interior, and reflected highlights. Use facet changes on crystal and leave clear passages through glass. | Check the intended Alpha on light and dark backgrounds. Keep the frame readable around a bright core. Actual emission depends on the target renderer. |

## Lighting and visual checks by asset type

| Asset type | Visual craft and inspection cues |
| --- | --- |
| Full cubes, repeating surfaces and connected textures (CTM) | Keep directional shading restrained under game lighting. Scan repeated surfaces for stripes and recurring bright spots. Beyond single-tile seam checks, assemble actual configured CTM tiles in an editable proof to verify isolated, horizontal, vertical, and corner joins. |
| Static 3D models | Place the main motif on broad faces and carry material and selected landmarks across edges. Use cut material, a broken rim, or a single quiet color on thin strips. Inspect backs, undersides, and inset walls from the views that reveal them. |
| Items and equipment icons | Use upper-left lighting, a darker colored contour with varied value, and breathing room for the silhouette (long tools may reach the corners). Compare sets over `mc_slot_frame` and `mc_hud`. |
| Plants and crops | Anchor roots to the bottom row, reserve gaps between stems, and group leaves. Distinguish growth stages by silhouette and mass, and check clusters for floating tips, dense intersections, and repetitive spacing. |
| Skins, entities and worn armor | Keep template locations, mirrored regions, and outer-layer transparency. Match landmarks across joints, verify texel density, wrap shading around 3D volume, and inspect all six viewing directions—the top-left of a flat UV sheet is not the universal light direction for every 3D face. Re-check every face sharing UV coordinates after localized edits. |
| GUI sprites, text and paintings | Protect readable negative space, symbol weight, and state contrast at native size. For resizable widgets, place corner details outside the stretch center and compare narrow and wide sizes. For paintings, judge large value masses at wall-view distance. |
| Particles, effects and animated blocks/fluids | Choose hard cutouts or intentional soft Alpha, and hold anchor, palette, and pixel scale steady. Compare ordered frames at 1× and check last-to-first loop wrap-around. For animated blocks and fluids, inspect `still` and `flowing` variants at display scale for flow direction, speed, and spatial seams independently of timing. |

## Minecraft-specific visual failure modes

Apply the 1× silhouette, grayscale, and `inspect_pixel_quality` checks in [Pixel Art Craft](../pixel-art-craft.md) first, then inspect for these Minecraft-specific issues:

- **Mixed pixel scale or mismatched texel density**: Often introduced by enlarging a sprite and painting only local details at the new resolution, or by non-uniform 3D UVs. For 3D faces, inspect [the face table](models-and-uvs.md#read-the-face-table) before repainting.
- **Cutout halo, missing detail or tint-channel conflict**: Remove accidental partial Alpha from hard cutouts while preserving deliberate glass, smoke, and glow transitions. Verify whether the target asset reserves a channel for biome or item tinting.
- **Shared-texture patch bleed**: A local edit altered other faces. Locate the affected slice and all intersecting UV footprints in [Static models and UVs](models-and-uvs.md), then adjust the shared artwork or allocate independent UV space when the model is editable.

For visual examples of vanilla style and common shading artifacts, see the [Blockbench Minecraft Style Guide](https://blockbench.net/wiki/guides/minecraft-style-guide/).
