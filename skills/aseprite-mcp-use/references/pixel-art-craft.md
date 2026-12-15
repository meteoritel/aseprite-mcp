# Pixel Art Craft

Use this guide for static pixel-art craft decisions, 1× visual diagnosis, `inspect_pixel_quality` interpretation, repeating tiles, and asset variants across canvas sizes. For multi-frame timelines and spritesheets, see [Animation & Spritesheets](animation-and-spritesheets.md).

## Scale Strategy by Canvas Size

| Scale | Contour & outline | Value clusters & palette | Dithering & surface detail |
| --- | --- | --- | --- |
| `<=16×16` | Selective colored outline (Sel-Out) or internal dark border; reserve 1–2px negative spaces that define identity | Tight connected clusters; every color must separate two planes at 1× | Avoid global dithering; use single-pixel specular accents only where they clarify form |
| `32×32` | Mix crisp outer Sel-Out with lighter internal creases to separate overlapping limbs or parts | Add one midtone transition step per major material before adding surface noise | Keep `draw_dither_detail` / `apply_dither_pattern` scoped to rough materials (stone, cloth, soil) |
| `64×64+` | Vary outline weight or drop outer outlines in favor of strong silhouette-to-background value contrast | Group broad lit, mid, and shadow planes first; inspect per-group silhouettes via `layer_groups` | Use `apply_dither_gradient` or localized Bayer patterns only after large value shapes read cleanly |

## Gate 1: Silhouette & Contour

Block the silhouette in a middle color on `base`. Reserve the negative spaces and notches that separate parts at the intended viewing size.

- **Single-call check**: Run `review_frame` with `preview_mode="layer"`, `layer_name="base"`, `diagnostic_views=["silhouette"]`, `thumbnail_sizes=["native"]`, `show_grid=true`, `preview_scale="auto"`.
- **Contour steps**: Follow edges across the grid—straight diagonals keep uniform step lengths; smooth curves change step length monotonically between intentional corners. Fix bumps or creases by moving coordinates with `draw_sprite_maps` or revising base geometry before shading.
- **Intentional symmetry**: Only mirror projections that are genuinely symmetric; shade and surface markings still follow the scene light. Check symmetric extents with `call_tool` -> `inspect_pixel_quality`:
  - Pass `checks=["symmetry"]` and `symmetry_axis={"orientation": "vertical", "coordinate": 7.5}` (use `.5` for even-width centers, e.g., `7.5` on a `16`-wide sprite, or integer coordinates for odd-width centers; coordinates are 0-based in source space).
  - Inspect sampled pairs of deviating edge coordinates and verify interior cutouts visually.

## Gate 2: Large Values & 1× Defects

Establish large lit, middle, and shadow planes before adding texture. Temporarily hide `highlight` with `set_layer_visibility(layer_name="highlight", visible=false)` to confirm the form still reads without specular accents, then restore visibility.

- **Single-call check**: Run `review_frame` with `diagnostic_views=["grayscale"]`, `thumbnail_sizes=["native"]`, `preview_scale="auto"`, `grid_mode="none"`.

| Symptom at 1× | Local grid fix |
| --- | --- |
| Center bulges everywhere; light hugs the entire border (**pillow shading**). | Assign one broad shadow cluster to the side turning away from the light and merge concentric bands back into their parent planes. |
| Lit and dark halves meet, yet a curved or angled surface reads flat (**pancake shading**). | Shift, taper, or redirect the lit cluster where the surface angle turns. |
| Adjacent stair-step ends align into a thick staircased ribbon (**banding**). | Offset one cluster's step boundary or merge the narrow band into the larger value plane. |
| An interior diagonal looks jagged in color while its silhouette is smooth. | Place one intermediate value pixel at the meeting point of two long steps; revert if adjacent planes fuse at 1×. |
| A transition looks grainy or borders turn muddy gray. | Restore solid clusters first, then apply `call_tool` -> `draw_dither_detail` only on rough materials that need grain. |

## Gate 3: Backgrounds, Quality Metrics & Edit Boundaries

- **Contrast backgrounds**: Run `review_frame` with the actual scene color (`#RRGGBB` or preset), a contrasting dark/light background, and `"checker"` whenever transparency matters. If a contour segment disappears against a background, adjust only the border value contrast along that segment.
- **Interpreting `inspect_pixel_quality`** (default `checks=["alpha", "isolated", "outline"]`):
  - `alpha`: Check `semi_transparent` (`0 < alpha < 255`) whenever hard-edged cutout transparency is required; semi-transparent pixels are expected only for intentional glass, glow, fog, or soft shadows.
  - `outline` measures the sampled window at source resolution. An edge pixel has nonzero alpha and touches the window border or exterior transparent space through a side. Flood fill uses four neighbors and excludes enclosed holes. Cropping with `region` can expose new edges. Include the full silhouette to assess its exterior.
    - Compare `mean_value` (mean of `max(R,G,B) / 255`) across `up`, `down`, `left` and `right` against the intended light. A corner contributes to each exposed side and only once to the overall `count`. Empty groups have a null mean.
    - `unique_colors` counts distinct edge RGBs across all nonzero alpha levels, or zero for an empty outline. `top_colors` gives each `color` (`#RRGGBB`), pixel `count` and first source-coordinate `sample` in row-major order. Entries rank by frequency, with ties in first-seen order. `sample_limit=0` leaves the list empty and keeps the totals. Use these locations to review accents and intentional monochrome edges at 1×. Color count alone is descriptive.
  - `isolated`: Review reported coordinates before cleaning. Keep intentional isolated pixels (eye glints, metal rivets, stars, 1px speculars). Only call `call_tool` -> `clean_isolated_pixels` with an explicit `layer_name` (and tight `region` on larger canvases) with `protect_diagonals=true` to remove genuine stray noise.
- **Localized edit boundaries**: Keep `filename`, `frame_index`, `region`, and cel selection consistent when reviewing with `before_id`. Confirm reported `changes` stay inside the requested edit area and original thickness is preserved.

### Contact sheets

Compare original projects directly with `review_contact_sheet`. Fixed `scale` (default 8) preserves relative source dimensions. Use `scale="auto"` to fit the sheet with the largest common integer from 1 to 16. For equally sized display areas, omit `scale` and set `panel_size` in output pixels. Each image scales by a whole number up to 16×. Choose a panel at least as large as the longest source edge.

```json
{
  "filenames": ["D:/art/small.aseprite", "D:/art/medium.aseprite", "D:/art/large.aseprite"],
  "labels": ["鲸鱼 16", "末影 32", "星光 64"],
  "label_font": "C:/Windows/Fonts/msyh.ttc",
  "panel_size": 256,
  "backgrounds": ["dark", "light"],
  "save_preview_to": "D:/art/comparison.png"
}
```

Use a locally installed font covering the labels. Find names with `call_tool(name="list_text_fonts", arguments={})`. Font collections use the first face. Without a font the built-in titles use uppercase bitmap glyphs. If automatic titles need missing glyphs, match the numbered `display_label` to the original `label` in each entry.

`columns` caps the pieces per group. Each group repeats the same pieces in background order. Read `preview_width` and `preview_height` for the PNG size. Each entry gives its source dimensions, `effective_scale` and `content_boxes` in background order. Mixed scales return `preview_scale=null`. If even 1× exceeds the budget, split the sources or backgrounds.

## Gate 4: Repeating Tiles & Asset Variants

- **Repeating surfaces (tiles & seamless backgrounds)**:
  - Set `region` to one complete repeat unit and run `review_frame` with `tile_preview=true`, `preview_scale="auto"`, `grid_mode="none"`.
  - Trace major veins/lines across opposite edges and scan for periodic bright or dark spots.
  - Run `call_tool` -> `inspect_pixel_quality` with `checks=["seams"]` on the tile `region` to measure left/right and top/bottom edge jumps.
- **Sets & variants**:
  - Compare pieces at native scale with `review_contact_sheet(scale=1)` (using `filenames`, `frame_indices`, or `slice_names`) to verify silhouette footprint, outline weight, and shared anchors.

| Variant type | What to preserve & tool to use | How to verify |
| --- | --- | --- |
| **Same shape, new color** | Keep silhouette, alpha, and cluster layout. Use `call_tool` -> `recolor_by_luminance` with a `target_palette` from `generate_color_ramp` on the target leaf image layer. Use `remap_colors_in_cel_range` for explicit color pairs. | Compare side-by-side at 1× and confirm major value planes stay separated if the target ramp has fewer steps. |
| **Local state change** | Edit a tight rectangle with `draw_sprite_maps` using one map with `x`, `y`, `rows` and `palette`. | Review the full canvas before and after the patch using `before_id`. Check that `changed_bounds` stays within the edit rectangle. |
| **Shape / stage change** | Keep the shared anchor and material palette; redraw the new silhouette and exposed faces on the relevant cels. | Compare silhouettes first (`diagnostic_views=["silhouette"]`), then check new overlaps and anchors at 1×. |
