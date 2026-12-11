# Pixel Art Craft

## Silhouette and contour

Block the silhouette in a middle color. Reserve the negative spaces that separate parts at the intended viewing size. Use `review_frame` with `thumbnail_sizes=["native"]` for the unscaled read and `show_grid=true` to locate specific steps on the enlarged panel. Use `preview_mode="layer"` and the exact base layer path to inspect a component on its own.

Follow the edge across the grid. Keep a straight diagonal's steps regular and let a curved run change step length gradually between designed corners. Inspect both halves of a part whose projection is intentionally symmetric. Adjust the affected coordinates with `draw_sprite_map` or revise the geometry that defines the contour.

Use `review_frame` on the target frame with `diagnostic_views=["silhouette"]` and `preview_scale="auto"` to isolate the contour. For a symmetric part, call the `inspect_pixel_quality` extension with `checks=["symmetry"]` and a `symmetry_axis` in source coordinates. Review the reported endpoints and inspect interior holes separately.

## Large values at 1×

Read the large lit, middle, and shadow shapes before adding texture. Inspect the base and shade cels to see whether the form still reads without the highlight layer. In a small sprite, preserve connected clusters and give isolated pixels a specific job. In larger art, use broad value groups to support small details.

Request `diagnostic_views=["grayscale"]` in `review_frame` and use `preview_scale=1` when it fits the image budget. The default `inspect_pixel_quality` checks report alpha, isolated colors, and exterior edge values. Use those readings to locate areas for visual review and keep intentional isolated accents.

| At 1× | Local edit |
| --- | --- |
| The center bulges everywhere and the light seems to follow the border (pillow shading). | Give the turning or shaded side one broad cluster and merge bands that add no useful form. |
| Bright and dark halves meet but the changing surface looks flat (pancake shading). | Change the width or direction of the light cluster at the surface turn. |
| Adjacent stair ends align into a thick stripe (banding). | Offset one cluster end or join it to a larger value shape. |
| A diagonal looks jagged in color while its silhouette reads cleanly. | Try one intermediate color where two long steps meet. Keep it if both clusters still read distinctly at 1×. |
| A gradient looks grainy or loses the edge. | Rejoin the large clusters. Apply `draw_dither_detail` through `call_tool` only where the material needs a textured transition. |

## Backgrounds and change review

Use `review_frame` with the actual scene color, a contrasting dark or light background, and a checker where transparency matters. Locate a disappearing edge before changing its neighboring values. For a local patch, capture a baseline that covers the entire area to protect. Keep file, frame, region, and cel selection consistent when reviewing with `before_id`. The reported changes should be confined to the intended area.

## Asset-specific checks

- **Sets and variants**. Use `review_contact_sheet(scale=1)` with the applicable file, frame, or slice selection. Compare alignment, outline thickness, and anchors at the same scale.
- **Repeating surfaces**. Choose one complete repeat unit as the region. Run `review_frame` on the target frame with `tile_preview=true` and `preview_scale="auto"` and trace lines across joins. Use `inspect_pixel_quality` with `checks=["seams"]` to locate opposite-edge differences. Inspect the repeated pattern visually for periodic bright or dark clusters.
- **Animation**. Review selected frames with `review_contact_sheet(frame_indices=...)`. Use `compare_frames` through `call_tool` to locate changed pixels across key frames. Check that fixed anchors stay in place and review the last-to-first transition at the intended playback timing.

| Variant | Preserve | Verify |
| --- | --- | --- |
| Same shape, different colors | Keep contours, Alpha, and cluster positions. Use `recolor_by_luminance` through `call_tool` for a target ramp, or `remap_colors_in_cel_range` for explicit color pairs. | Compare corresponding value groups and check that major planes remain distinct. |
| Local state | Use the same canvas and edit the selected region with `draw_sprite_map`. | Compare against `before_id` and check that the unedited area stays pixel-identical. |
| Shape change | Keep the intentional anchor and shared material colors. Draw the new silhouette and exposed surfaces on the relevant cels. | Compare silhouettes first, then inspect new edges and overlaps in color. |
