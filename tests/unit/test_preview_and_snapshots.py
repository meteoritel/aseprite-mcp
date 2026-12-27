"""Preview budget planning on external rasters and session snapshot eviction."""

from io import BytesIO

from PIL import Image
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from aseprite_mcp.core import review_snapshots
from aseprite_mcp.core.contracts import Region
from aseprite_mcp.core.review_snapshots import ReviewBaseline, ReviewSnapshots
from aseprite_mcp.tools import review
from support import failure, payload, run

pytestmark = pytest.mark.unit


def test_preview_budget_returns_one_scale_retry_and_preserves_3x_layout_on_external_png(tmp_path):
    wide_png = tmp_path / "wide.png"
    source = Image.new("RGBA", (144, 54), (0, 0, 0, 0))
    source.putpixel((0, 0), (255, 0, 0, 255))
    source.save(wide_png)

    options = {
        "filename": str(wide_png),
        "frame_index": 1,
        "backgrounds": ["light", "#ebd8af"],
        "diagnostic_views": ["grayscale"],
        "grid_mode": "none",
        "show_grid": False,
    }
    message = failure(review.review_frame(**options, preview_scale=4))
    assert "preview_scale=3" in message and "1176" in message

    retried_call = run(review.review_frame(**options, preview_scale=3))
    retried = payload(retried_call)
    assert retried["preview_scale"] == 3
    assert [item["view"] for item in retried["previews"]] == ["color", "grayscale"]
    image_blocks = retried_call.pngs
    assert len(image_blocks) == 2
    with Image.open(BytesIO(image_blocks[0])) as color_strip:
        # 2 columns of (144*3)=432px panels + 3*8px padding = 888px wide; 8+13+162+8 = 191px tall.
        assert color_strip.size == (888, 191)
        assert color_strip.getpixel((8, 21)) == (255, 0, 0, 255)

    single_view = payload(run(review.review_frame(
        filename=str(wide_png),
        frame_index=1,
        backgrounds=["light", "#ebd8af"],
        diagnostic_views=None,
        grid_mode="none",
        show_grid=False,
        preview_scale=4,
    )))
    assert single_view["preview_scale"] == 4

    auto = payload(run(review.review_frame(**options, preview_scale="auto")))
    assert auto["preview_scale"] == 3


def test_tile_diagnostic_auto_scale_and_thumbnail_strip_on_external_png(tmp_path):
    large = tmp_path / "large.png"
    Image.new("RGBA", (128, 128), (20, 40, 60, 255)).save(large)
    all_views = {"tile_preview": True, "diagnostic_views": ["silhouette", "grayscale"]}
    fitted = payload(run(review.review_frame(
        filename=str(large), frame_index=1, preview_scale="auto", **all_views,
    )))
    assert fitted["preview_scale"] == 2
    assert "image budget" in failure(review.review_frame(
        filename=str(large), frame_index=1, preview_scale=8, **all_views,
    ))

    raster = tmp_path / "reference.png"
    Image.new("RGBA", (64, 32), "#12345680").save(raster)
    called = run(review.review_frame(
        filename=str(raster),
        frame_index=1,
        preview_scale=1,
        thumbnail_sizes=[32],
        region=Region(x=4, y=2, width=48, height=24),
    ))
    raw_png = called.pngs[0]
    with Image.open(BytesIO(raw_png)) as strip:
        assert strip.size == (64, 90)
        assert strip.getpixel((16, 66)) == (18, 52, 86, 128)


@pytest.mark.parametrize("max_records,max_bytes", [(2, 40), (32, 20)])
def test_snapshot_budget_evicts_oldest_by_count_and_bytes_without_aseprite(monkeypatch, max_records, max_bytes):
    monkeypatch.setattr(review_snapshots, "MAX_REVIEW_SNAPSHOTS", max_records)
    monkeypatch.setattr(review_snapshots, "MAX_REVIEW_SNAPSHOT_BYTES", max_bytes)
    cache = ReviewSnapshots()

    def make_baseline(width: int) -> ReviewBaseline:
        return ReviewBaseline(
            filename="D:/art/icon.aseprite",
            frame=1,
            region=Region(width=width, height=1),
            layer_paths=(),
            composite=b"\x00\x00\x00\x00" * width,
            cels=(),
        )

    ids: list[str | None] = []
    for _ in range(3):
        with cache.record(make_baseline(2)) as snap_id:
            ids.append(snap_id)
    assert None not in ids and len(set(ids)) == 3

    # Oversized single baseline yields None and must NOT evict existing recent snapshots.
    with cache.record(make_baseline(max_bytes // 4 + 1)) as oversized_id:
        assert oversized_id is None

    with pytest.raises(ToolError, match="Review the same target again"):
        cache.get(ids[0])
    assert cache.get(ids[1]).region.width == 2
    assert cache.get(ids[2]).region.width == 2

    # Raising before exiting `record()` must not store an incomplete snapshot.
    aborted_id = None
    with pytest.raises(RuntimeError, match="abort"):
        with cache.record(make_baseline(1)) as candidate:
            aborted_id = candidate
            raise RuntimeError("abort")
    assert aborted_id is not None
    with pytest.raises(ToolError, match="Unknown or expired before_id"):
        cache.get(aborted_id)


def test_mc_slot_frame_wraps_icon_with_recessed_bevel_without_altering_artwork(tmp_path):
    icon_path = tmp_path / "sword_icon.png"
    icon = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    icon.putpixel((0, 0), (220, 40, 40, 255))
    icon.putpixel((15, 15), (40, 180, 220, 255))
    icon.save(icon_path)

    # Single-background frame review wraps 16x16 in a 18x18 recessed MC slot scaled nearest-neighbor.
    single = run(review.review_frame(
        filename=str(icon_path), frame_index=1, backgrounds=["mc_slot_frame"], preview_scale=2, grid_mode="none",
    ))
    with Image.open(BytesIO(single.pngs[0])) as img:
        assert img.size == (36, 36)
        # Top-left bevel (#373737), bottom-right bevel (#FFFFFF), and authentic neutral top-right corner (#8B8B8B).
        assert img.getpixel((0, 0)) == (0x37, 0x37, 0x37, 255)
        assert img.getpixel((35, 35)) == (0xFF, 0xFF, 0xFF, 255)
        assert img.getpixel((35, 0)) == (0x8B, 0x8B, 0x8B, 255)
        # Artwork pixels sit intact at (scale, scale) inside the slot frame.
        assert img.getpixel((2, 2)) == (220, 40, 40, 255)
        assert img.getpixel((33, 33)) == (40, 180, 220, 255)
        assert img.getpixel((4, 4)) == (0x8B, 0x8B, 0x8B, 255)

    # Multi-background + native thumbnail preserves exact 18x18 1x slot and tile preview fits cleanly.
    multi = run(review.review_frame(
        filename=str(icon_path), frame_index=1,
        backgrounds=["mc_slot_frame", "mc_slot"], thumbnail_sizes=["native"],
        tile_preview=True, preview_scale=2, grid_mode="none",
    ))
    assert [p.view for p in multi.data.previews] == ["color", "tile"]
    with Image.open(BytesIO(multi.pngs[1])) as tiled:
        assert tiled.size == (100, 100)  # (16*3 + 2) * 2 = 100

    # Contact sheet keeps content_boxes aligned strictly to scaled artwork, with bevel outside.
    sheet_call = run(review.review_contact_sheet(
        filenames=[str(icon_path)], backgrounds=["mc_slot_frame", "mc_dark"], scale=2,
    ))
    entry = sheet_call.data.entries[0]
    slot_box, dark_box = entry.content_boxes
    assert (slot_box.width, slot_box.height) == (32, 32)
    assert slot_box.x == dark_box.x and slot_box.y < dark_box.y
    with Image.open(BytesIO(sheet_call.pngs[0])) as sheet:
        assert sheet.getpixel((slot_box.x, slot_box.y)) == (220, 40, 40, 255)
        assert sheet.getpixel((slot_box.x - 1, slot_box.y - 1)) == (0x37, 0x37, 0x37, 255)
        assert sheet.getpixel((slot_box.x + slot_box.width, slot_box.y + slot_box.height)) == (0xFF, 0xFF, 0xFF, 255)
