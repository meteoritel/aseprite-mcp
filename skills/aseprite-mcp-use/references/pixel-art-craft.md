# Pixel Art Craft

Use this guide for static pixel-art craft decisions, semantic layer organization, 1× visual diagnosis, `inspect_pixel_quality` interpretation, repeating tiles, contact sheets, and asset variants across canvas sizes. For multi-frame timelines and spritesheets, see [Animation & Spritesheets](animation-and-spritesheets.md); for PNG atlas migration and fidelity-critical row patches, see [Atlas & UI Migration](atlas-and-ui-migration.md).

## Layer Stack & Shading Ramps

- **Semantic layer stack (bottom to top)**: `base` -> `shade` -> `highlight` -> `accents` / `outline`.
- **Occlusion boundary**: Place `outline` **below** `accents` when decorative accessories protrude past the main silhouette; place `outline` **above** `highlight` when accessories sit strictly inside the contour.
- **Per-piece & per-material group isolation**: Pass `layer_groups` to `create_canvas` (or expand later with `add_group` and `add_layer`) so `outline_cel`, `drop_shadow`, and color adjustments stay isolated to exact paths such as `["helmet", "base"]`. For multi-material assets (e.g., a wooden handle with an iron blade or ceramic trim), separate each material into its own layer group (`wood`, `iron`, `trim`) and keep specular accents/refinements on a dedicated layer—this preserves material identity even when two materials share similar RGBs, letting you swap one material's ramp via `recolor_by_luminance` without touching other parts. Keep single-patch fixes, simple icons, and single-material recolors on the short direct `draw_sprite_maps` path. Use `rename_layer` to keep semantic roles clear.
- **Shading ramps & stored palettes**: `generate_color_ramp` defaults to `tone_mode="cool_shadow"` and `preserve_endpoint_contrast=True`, shifting shadows toward cool hues and preventing pale endpoints from collapsing into repeated `#FFFFFF` or `#000000`. Switch to `tone_mode="warm_shadow"` or `"linear"` when warm shadows or fixed linear hue offsets are desired. Store a planned palette with `create_canvas(palette=...)`, `set_palette`, or `draw_sprite_maps(sync_palette=true)`; `quantize_to_palette` snaps pixels to that stored palette. Distinguish design-time value plans (per-material ramp steps) from `diagnostic_views=["grayscale"]` and `checks=["luminance"]`, which measure final rendered sRGB luminance.
- **UI panels & bevels**: For pixel UI panels and slots, discover `draw_bevel_panel` (`preset`: `"custom"`, `"mc_slot"`, `"mc_panel"`, `"mc_button"`), or define a template slice with `create_slice` + `set_slice_center` and render arbitrary dimensions via `draw_nine_slice_panel`.

## Scale Strategy by Canvas Size

Treat size tiers as practical craft guidelines rather than hard cutoffs; intermediate sizes (such as `24×24`) blend adjacent techniques based on silhouette complexity and viewing scale.

| Scale | Contour & outline | Value clusters & palette | Dithering & surface detail |
| --- | --- | --- | --- |
| `<=16×16` | Selective colored outline (Sel-Out) or internal dark border; reserve 1–2px negative spaces that define identity | Tight connected clusters; every color must separate two planes at 1× | Avoid global dithering; use single-pixel specular accents only where they clarify form |
| `32×32` | Mix crisp outer Sel-Out with lighter internal creases to separate overlapping limbs or parts | Add one midtone transition step per major material before adding surface noise | Keep `draw_dither_detail` / `apply_dither_pattern` scoped to rough materials (stone, cloth, soil) |
| `64×64+` | Vary outline weight or drop outer outlines in favor of strong silhouette-to-background value contrast | Group broad lit, mid, and shadow planes first; inspect per-group silhouettes via `layer_groups` | Use `apply_dither_gradient` or localized Bayer patterns only after large value shapes read cleanly |

## Gate 1: Silhouette & Contour

Block the silhouette in a middle color on `base`. Reserve the negative spaces and notches that separate parts at the intended viewing size.

Requires an existing `.aseprite` project with frame 1 and image layer `"base"` (replace the example path with your project):

**Example (`review_frame`)**:

```json
{"filename": "D:/art/hero.aseprite", "frame_index": 1, "layer_name": "base", "preview_mode": "layer", "diagnostic_views": ["silhouette"], "thumbnail_sizes": ["native"], "show_grid": true, "preview_scale": "auto", "grid_mode": "none"}
```

- **Contour steps**: Follow edges across the grid—straight diagonals keep uniform step lengths; smooth curves change step length monotonically between intentional corners. Fix bumps or creases by moving coordinates with `draw_sprite_maps` or revising base geometry before shading.
- **Intentional symmetry**: Only mirror projections that are genuinely symmetric; shade and surface markings still follow the scene light. Check symmetric extents with `call_tool` -> `inspect_pixel_quality` using `checks=["symmetry"]` and `symmetry_axis={"orientation": "vertical", "coordinate": 7.5}` (use `.5` for even-width centers, e.g., `7.5` on a `16`-wide sprite, or integer coordinates for odd-width centers; coordinates are 0-based in source space). Inspect sampled pairs of deviating edge coordinates and verify interior cutouts visually.

## Gate 2: Large Values & 1× Defects

Establish large lit, middle, and shadow planes before adding surface texture.

Requires an existing `.aseprite` project with frame 1:

**Example (`review_frame`)**:

```json
{"filename": "D:/art/hero.aseprite", "frame_index": 1, "diagnostic_views": ["grayscale"], "thumbnail_sizes": ["native"], "preview_scale": "auto", "grid_mode": "none"}
```

| Symptom at 1× | Local grid fix |
| --- | --- |
| Center bulges everywhere; light hugs the entire border (**pillow shading**). | Assign one broad shadow cluster to the side turning away from the light and merge concentric bands back into their parent planes. |
| Lit and dark halves meet, yet a curved or angled surface reads flat (**pancake shading**). | Shift, taper, or redirect the lit cluster where the surface angle turns. |
| Adjacent stair-step ends align into a thick staircased ribbon (**banding**). | Offset one cluster's step boundary or merge the narrow band into the larger value plane. |
| An interior diagonal looks jagged in color while its silhouette is smooth. | Place one intermediate value pixel at the meeting point of two long steps; revert if adjacent planes fuse at 1×. |
| A transition looks grainy or borders turn muddy gray. | Restore solid clusters first, then apply `call_tool` -> `draw_dither_detail` only on rough materials that need grain. |

## Gate 3: Backgrounds, Quality Metrics & Edit Boundaries

- **Contrast backgrounds**: Add `backgrounds` to `review_frame` with the actual scene color (`#RRGGBB` or preset), a contrasting dark/light background, and `"checker"` whenever transparency matters. If a contour segment disappears against a background, adjust only the border value contrast along that segment.
- **Interpreting `inspect_pixel_quality`** (default `checks=["alpha", "isolated", "outline"]`):

Requires an existing `.aseprite` project or external raster image at frame 1:

**Example (`call_tool` -> `inspect_pixel_quality`)**:

```json
{"name": "inspect_pixel_quality", "arguments": {"filename": "D:/art/hero.aseprite", "frame_index": 1, "checks": ["alpha", "isolated", "outline"]}}
```

  - `alpha`: Check `semi_transparent` (`0 < alpha < 255`) whenever hard-edged cutout transparency is required; semi-transparent pixels are expected only for intentional glass, glow, fog, or soft shadows.
  - `outline` measures the sampled window at source resolution. An edge pixel has nonzero alpha and touches the window border or exterior transparent space through a side. Flood fill uses four neighbors and excludes enclosed holes. Cropping with `region` can expose new edges; include the full silhouette to assess its exterior.
    - Compare `mean_value` (mean of `max(R,G,B) / 255`) across `up`, `down`, `left`, and `right` against the intended light. A corner contributes to each exposed side and only once to the overall `count`. Empty groups have a null mean.
    - `unique_colors` counts distinct edge RGBs across all nonzero alpha levels, or zero for an empty outline. `top_colors` gives each `color` (`#RRGGBB`), pixel `count`, and first source-coordinate `sample` in row-major order. Entries rank by frequency, with ties in first-seen order. `sample_limit=0` leaves the list empty and keeps the totals. Use these locations to review accents and intentional monochrome edges at 1×. Color count alone is descriptive.
  - `isolated`: Counts fully opaque (`alpha == 255`) pixels with no exact same-RGBA neighbor in the 8-neighborhood; the denominator `ratio` is the opaque pixel count, and transparent/semi-transparent pixels are excluded. Highlights, flower tips, or rivets touching other opaque colors still count as `isolated`. Reports its criteria fields directly (`pixel_filter`, `neighborhood`, `match_rule`, `denominator`, `transparent_handling`).
  - `components`: Opt-in check grouping non-transparent pixels (`alpha > 0`) into connected islands (`component_connectivity=8` by default, or `4`). Use `count`, `largest_area`, `single_pixel_count`, `single_pixel_samples`, and `components[].bounds` to tell floating specks apart from attached accents.
  - `seams`: Opt-in check for repeat units comparing opposite edges (`left_right`, `top_bottom`) alongside each axis's `interior_mean_delta` baseline and `relative_ratio`, with anomalous edge coordinates ranked highest-delta first. Compare `relative_ratio` visually before editing so high-contrast stone or brick textures are not misread as seam defects.
  - `luminance`: Opt-in check measuring sRGB relative luminance (`min_luminance`, `max_luminance`, `mean_luminance`, `luminance_span`, `darkest`, `lightest`, and darkest-to-lightest `ordered_colors`) across visible pixels (`alpha > 0`). Kept distinct from HSV `outline.mean_value`.
  - Review reported coordinates before cleaning. Keep intentional isolated pixels (eye glints, metal rivets, stars, 1px speculars). Only call `call_tool` -> `clean_isolated_pixels` with an explicit `layer_name` (and tight `region` on larger canvases) with `protect_diagonals=true` to remove genuine stray noise—note it uses a separate 4-neighbor dominant-color replacement rule rather than removing every `isolated` pixel.
- Inspect the changed bounds and outline thickness after a local edit.

### Contact sheets

Compare original projects, GIFs, or external rasters directly with `review_contact_sheet` (always provide exactly one of `filenames`, `frame_indices`, or `slice_names`; choose either `scale` or `panel_size`, never both). Fixed `scale` (default 8) preserves relative source dimensions; `scale="auto"` fits the sheet with the largest common integer from 1 to 16. For equally sized display areas, omit `scale` and set `panel_size` in output pixels (at least as large as the longest source edge; each item scales by a whole number up to 16×).

Requires existing source files; replace `<local_cjk_font_from_list_text_fonts>` with a font name or `.ttf`/`.otf`/`.ttc` path installed on this host, and omit `save_preview_to` unless a persistent PNG was requested:

**Example (`review_contact_sheet`)**:

```json
{
  "filenames": ["D:/art/small.aseprite", "D:/art/medium.aseprite", "D:/art/large.aseprite"],
  "labels": ["鲸鱼 16", "末影 32", "星光 64"],
  "label_font": "<local_cjk_font_from_list_text_fonts>",
  "panel_size": 256,
  "backgrounds": ["dark", "light"],
  "save_preview_to": "D:/art/comparison.png"
}
```

Find fonts with `list_text_fonts`. Titles preserve case. For missing glyphs, set `label_font` to a compatible font such as `msyh.ttc` or `NotoSansCJK-Regular.ttc`. Automatic titles fall back to numbered `display_label` values linked to `entries[].label`.

`columns` sets the target items per group; each group repeats the same items in `backgrounds` order. By default `overflow_policy="wrap"` reduces columns to fit the budget (reporting `requested_columns` and `layout_adjustment_reason` when wrapped); pass `overflow_policy="fit_scale"` to keep columns aligned and shrink scale when needed (reporting `requested_scale`, `preview_scale`, and `layout_adjustment_reason`). Read `preview_width` and `preview_height` for the PNG dimensions. Each entry reports source dimensions, `effective_scale`, and `content_boxes` in background order. Mixed scales return `preview_scale=null`. If even 1× exceeds the budget, split the sources or backgrounds.

## Gate 4: Repeating Tiles & Asset Variants

- **Repeating surfaces (tiles & seamless backgrounds)**:
  - Set `region` to one complete repeat unit and add `tile_preview=true`, `preview_scale="auto"`, `grid_mode="none"` to a `review_frame` call with explicit `frame_index`.
  - Trace major veins/lines across opposite edges and scan for periodic bright or dark spots.
  - Run `call_tool` -> `inspect_pixel_quality` with `checks=["seams"]` on the tile `region` to measure left/right and top/bottom edge jumps.
- **Sets & variants**:
  - Compare pieces at native scale by passing `scale=1` together with your source selector (`filenames`, `frame_indices`, or `slice_names`) in `review_contact_sheet` to verify silhouette footprint, outline weight, and shared anchors.

| Variant type | What to preserve & tool to use | How to verify |
| --- | --- | --- |
| **Same shape, new color** | Keep silhouette, alpha, and cluster layout. Use `call_tool` -> `recolor_by_luminance` with a `target_palette` from `generate_color_ramp` on the target leaf image layer. Use `remap_colors_in_cel_range` for explicit color pairs. | Compare side-by-side at 1× and confirm major value planes stay separated if the target ramp has fewer steps. |
| **Local state change** | Edit a tight rectangle with `draw_sprite_maps` using one map with `x`, `y`, `rows`, and `palette`. | Review the full canvas before and after the patch using `before_id`. Check that `changed_bounds` stays within the edit rectangle. |
| **Shape / stage change** | Keep the shared anchor and material palette; redraw the new silhouette and exposed faces on the relevant cels. | Compare silhouettes first (`diagnostic_views=["silhouette"]`), then check new overlaps and anchors at 1×. |
