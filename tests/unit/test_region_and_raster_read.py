"""Shared region contracts with asymmetric external PNG oracles and zero-subprocess raster reads."""

from PIL import Image
import pytest

from aseprite_mcp.core import state
from aseprite_mcp.core.commands import AsepriteCommand
from aseprite_mcp.core.contracts import Region
from aseprite_mcp.tools import analysis, native_fx, quality, review, sprite_map
from support import digest, failure, payload, run

pytestmark = pytest.mark.unit


def _decode_map_pixels(grid: dict) -> dict[tuple[int, int], tuple[int, int, int, int]]:
    decoded: dict[tuple[int, int], tuple[int, int, int, int]] = {}
    for row_idx, row in enumerate(grid["rows"]):
        for col_idx, ch in enumerate(row):
            if ch == grid["transparent"]:
                decoded[(col_idx, row_idx)] = (0, 0, 0, 0)
            else:
                raw_hex = grid["palette"][ch].lstrip("#")
                if len(raw_hex) == 6:
                    raw_hex += "ff"
                decoded[(col_idx, row_idx)] = tuple(bytes.fromhex(raw_hex))
    return decoded


def test_review_region_roundtrips_into_get_sprite_map_against_hardcoded_asymmetric_oracle(tmp_path):
    png_path = tmp_path / "asymmetric.png"
    # 5x4 non-square image with distinct sentinel pixels both inside and around (x=1, y=2, width=3, height=2).
    source = Image.new("RGBA", (5, 4), (0, 0, 0, 0))
    source.putpixel((0, 0), (250, 10, 10, 255))   # outside top-left sentinel
    source.putpixel((2, 1), (10, 250, 10, 255))   # outside row above crop
    source.putpixel((4, 2), (10, 10, 250, 255))   # outside col right of crop
    source.putpixel((1, 2), (17, 34, 51, 255))    # crop local (0, 0)
    source.putpixel((3, 2), (68, 85, 102, 128))   # crop local (2, 0) semi-transparent
    source.putpixel((2, 3), (119, 136, 153, 255)) # crop local (1, 1)
    source.save(png_path)

    target = Region(x=1, y=2, width=3, height=2)
    reviewed = payload(run(review.review_frame(
        filename=str(png_path), frame_index=1, region=target, grid_mode="none", show_grid=False,
    )))
    assert reviewed["region"] == {"x": 1, "y": 2, "width": 3, "height": 2}

    via_review = payload(run(sprite_map.get_sprite_map(
        filename=str(png_path), region=reviewed["region"],
    )))
    assert (via_review["x"], via_review["y"], via_review["width"], via_review["height"]) == (1, 2, 3, 2)
    expected_pixels = {
        (0, 0): (17, 34, 51, 255),
        (1, 0): (0, 0, 0, 0),
        (2, 0): (68, 85, 102, 128),
        (0, 1): (0, 0, 0, 0),
        (1, 1): (119, 136, 153, 255),
        (2, 1): (0, 0, 0, 0),
    }
    assert _decode_map_pixels(via_review) == expected_pixels

    via_flat = payload(run(sprite_map.get_sprite_map(
        filename=str(png_path), x=1, y=2, width=3, height=2,
    )))
    via_both = payload(run(sprite_map.get_sprite_map(
        filename=str(png_path), region=target, x=1, y=2, width=3, height=2,
    )))
    assert _decode_map_pixels(via_flat) == expected_pixels
    assert _decode_map_pixels(via_both) == expected_pixels

    conflict = failure(sprite_map.get_sprite_map(
        filename=str(png_path), region=target, x=2,
    ))
    assert "Conflicting region fields" in conflict and "region.x=1" in conflict and "x=2" in conflict
    assert "Specify both width and height" in failure(sprite_map.get_sprite_map(
        filename=str(png_path), width=3,
    ))


def test_external_raster_read_fast_paths_use_zero_subprocesses_and_preserve_active_file(tmp_path, monkeypatch):
    anchored = str(tmp_path / "anchored.aseprite")
    state.set_active_file(anchored)

    async def fail_if_spawned(args):
        raise AssertionError(f"External raster fast path must not spawn Aseprite: {args}")

    monkeypatch.setattr(AsepriteCommand, "run_command", staticmethod(fail_if_spawned))

    ref_png = tmp_path / "reference.png"
    img = Image.new("RGBA", (4, 2), (0, 0, 0, 0))
    img.putpixel((0, 0), (255, 0, 0, 255))
    img.putpixel((1, 0), (255, 0, 0, 255))
    img.putpixel((2, 0), (0, 255, 0, 128))
    img.save(ref_png)
    before_bytes = digest(ref_png)

    stats = payload(run(analysis.get_color_stats(filename=str(ref_png))))
    assert stats["unique_colors"] == 2 and stats["opaque_pixels"] == 3
    assert stats["top_colors"][0] == {"color": "#FF0000", "count": 2}

    grid = payload(run(sprite_map.get_sprite_map(filename=str(ref_png))))
    assert (grid["source"], grid["width"], grid["height"]) == ("composite", 4, 2)
    assert len(grid["palette"]) == 2

    reviewed = payload(run(review.review_frame(filename=str(ref_png), frame_index=1, backgrounds=["mc_hud"])))
    assert reviewed["region"] == {"x": 0, "y": 0, "width": 4, "height": 2}

    extracted = payload(run(native_fx.extract_palette(filename=str(ref_png), max_colors=8)))
    assert extracted["count"] == 2 and set(extracted["colors"]) == {"#FF0000", "#00FF00"}
    assert extracted["transparent_index"] == 0

    inset_png = tmp_path / "inset.png"
    inset = Image.new("RGB", (3, 3), (0, 0, 0))
    inset.putpixel((1, 1), (255, 255, 255))
    inset.save(inset_png)
    full_outline = payload(run(quality.inspect_pixel_quality(filename=str(inset_png), checks=["outline"])))["outline"]
    assert full_outline["count"] == 8 and full_outline["unique_colors"] == 1
    assert full_outline["top_colors"] == [{"color": "#000000", "count": 8, "sample": [0, 0]}]

    cropped_outline = payload(run(quality.inspect_pixel_quality(
        filename=str(inset_png), checks=["outline"], region=Region(x=1, y=1, width=1, height=1), sample_limit=0,
    )))["outline"]
    assert cropped_outline["count"] == 1 and cropped_outline["mean_value"] == 1
    assert cropped_outline["top_colors"] == []

    bmp_path = tmp_path / "reference.bmp"
    Image.new("RGB", (2, 2), (1, 2, 3)).save(bmp_path)
    external_alpha = payload(run(quality.inspect_pixel_quality(
        filename=str(bmp_path), checks=["alpha"], region=Region(x=-1, y=0, width=2, height=2),
    )))
    assert external_alpha["source"] == "raster"
    assert external_alpha["alpha"] == {"opaque": 2, "transparent": 2, "semi_transparent": 0, "samples": []}

    assert digest(ref_png) == before_bytes
    assert state.get_active_file() == anchored
