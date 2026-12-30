"""Lossless indexed PNG staging: bit depth, unified transparency, metadata, auto choice, and indexed limits."""

import struct
import zlib

from PIL import Image, ImageCms
from mcp.server.mcpserver.exceptions import ToolError
import pytest

from aseprite_mcp.core.png_encoding import apply_png_encoding, describe_png_encoding, matches_png
from support import PNG_SIGNATURE, build_png_chunk, parse_png_binary

pytestmark = pytest.mark.unit


def _insert_metadata(path, chunks):
    raw = path.read_bytes()
    assert raw[:8] == PNG_SIGNATURE
    # PNG signature + IHDR chunk = 33 bytes; metadata must precede PLTE/IDAT.
    path.write_bytes(raw[:33] + b"".join(build_png_chunk(t, d) for t, d in chunks) + raw[33:])


def _rgb_metadata() -> list[tuple[bytes, bytes]]:
    return [
        (b"gAMA", struct.pack(">I", 45455)),
        (b"cHRM", struct.pack(">8I", 31270, 32900, 64000, 33000, 30000, 60000, 15000, 6000)),
    ]


def test_default_leaves_staged_png_untouched(tmp_path):
    path = tmp_path / "source.png"
    Image.new("RGBA", (2, 2), (12, 34, 56, 78)).save(path)
    before = path.read_bytes()
    result = apply_png_encoding(path, "default")
    assert result.encoding == "default" and result.applied is False
    assert path.read_bytes() == before
    assert describe_png_encoding(result) == ""


@pytest.mark.parametrize("entries, bit_depth", [(2, 1), (3, 2), (4, 2), (5, 4), (16, 4), (17, 8), (256, 8)])
def test_indexed_selects_smallest_legal_bit_depth(tmp_path, entries, bit_depth):
    path = tmp_path / "source.png"
    image = Image.new("RGBA", (entries, 1), (0, 0, 0, 0))
    for index in range(1, entries):
        image.putpixel((index, 0), (index, (index * 7) % 256, (index * 13) % 256, 255))
    image.save(path)

    result = apply_png_encoding(path, "indexed")
    parsed = parse_png_binary(path)
    assert result.applied is True and result.palette_entries == entries and result.bit_depth == bit_depth
    assert parsed["color_type"] == 3 and parsed["bit_depth"] == bit_depth
    assert len(parsed["palette"]) == entries
    assert parsed["palette"][0] == (0, 0, 0)
    assert parsed["trns"] == b"\x00"
    order = parsed["chunk_order"]
    assert order.index("PLTE") < order.index("tRNS") < order.index("IDAT")
    with Image.open(path) as decoded:
        assert decoded.convert("RGBA").tobytes() == image.tobytes()


def test_indexed_unifies_transparent_pixels_and_orders_semitransparent_before_opaque(tmp_path):
    path = tmp_path / "source.png"
    image = Image.new("RGBA", (4, 2), (0, 0, 0, 0))
    image.putpixel((0, 0), (10, 20, 30, 0))
    image.putpixel((1, 0), (40, 50, 60, 0))
    image.putpixel((2, 0), (1, 2, 3, 100))
    image.putpixel((3, 0), (4, 5, 6, 200))
    image.putpixel((0, 1), (7, 8, 9, 255))
    image.putpixel((1, 1), (9, 9, 9, 255))
    image.save(path)

    result = apply_png_encoding(path, "indexed")
    parsed = parse_png_binary(path)
    assert result.applied is True and result.palette_entries == 5 and result.bit_depth == 4
    assert parsed["palette"] == [(0, 0, 0), (1, 2, 3), (4, 5, 6), (7, 8, 9), (9, 9, 9)]
    assert parsed["trns"] == bytes([0, 100, 200])
    with Image.open(path) as decoded:
        rgba = decoded.convert("RGBA")
        for position in [(0, 0), (1, 0), (2, 1), (3, 1)]:
            assert rgba.getpixel(position) == (0, 0, 0, 0)
        assert rgba.getpixel((2, 0)) == (1, 2, 3, 100)
        assert rgba.getpixel((3, 0)) == (4, 5, 6, 200)
        assert rgba.getpixel((0, 1)) == (7, 8, 9, 255)
        assert rgba.getpixel((1, 1)) == (9, 9, 9, 255)


@pytest.mark.parametrize("written,requested,hidden_rgb_matches", [
    ("default", "default", False), ("default", "auto", False), ("default", "indexed", False),
    ("indexed", "default", False), ("indexed", "auto", True), ("indexed", "indexed", True),
])
def test_equivalence_depends_on_existing_png_and_requested_encoding(tmp_path, written, requested, hidden_rgb_matches):
    path = tmp_path / "cutout.png"
    original = Image.new("RGBA", (2, 1), (10, 20, 30, 0))
    original.putpixel((1, 0), (20, 30, 40, 1))
    original.save(path)
    apply_png_encoding(path, written)
    before = path.read_bytes()

    candidate = original.copy()
    candidate.putpixel((0, 0), (90, 80, 70, 0))
    assert matches_png(path.read_bytes(), candidate, requested) is hidden_rgb_matches
    assert candidate.getpixel((0, 0)) == (90, 80, 70, 0)

    with Image.open(path) as decoded:
        exact = decoded.convert("RGBA")
    assert matches_png(path.read_bytes(), exact, requested)
    for changed in ((21, 30, 40, 1), (20, 30, 40, 2)):
        exact.putpixel((1, 0), changed)
        assert not matches_png(path.read_bytes(), exact, requested)
    assert path.read_bytes() == before


def test_existing_palette_is_compared_as_decoded(tmp_path):
    path = tmp_path / "palette.png"
    existing = Image.new("P", (1, 1))
    existing.putpalette([10, 20, 30])
    existing.save(path, transparency=0)
    candidate = Image.new("RGBA", (1, 1), (10, 20, 30, 0))
    assert matches_png(path.read_bytes(), candidate, "default")
    assert not matches_png(path.read_bytes(), candidate, "indexed")


def test_equivalence_requires_a_single_png_frame_of_the_same_size(tmp_path):
    path = tmp_path / "image.png"
    image = Image.new("RGBA", (2, 2), "red")
    image.save(path, format="BMP")
    assert not matches_png(path.read_bytes(), image, "default")
    image.save(path, save_all=True, append_images=[Image.new("RGBA", image.size, "blue")])
    assert not matches_png(path.read_bytes(), image, "default")
    image.save(path)
    assert not matches_png(path.read_bytes(), Image.new("RGBA", (4, 1), "red"), "default")


def test_indexed_opaque_image_omits_trns_and_keeps_exact_pixels(tmp_path):
    path = tmp_path / "source.png"
    image = Image.new("RGBA", (2, 1))
    image.putpixel((0, 0), (200, 100, 50, 255))
    image.putpixel((1, 0), (10, 20, 30, 255))
    image.save(path)
    result = apply_png_encoding(path, "indexed")
    parsed = parse_png_binary(path)
    assert result.palette_entries == 2 and result.bit_depth == 1
    assert parsed["palette"] == [(10, 20, 30), (200, 100, 50)]
    assert parsed["trns"] is None
    with Image.open(path) as decoded:
        assert decoded.convert("RGBA").tobytes() == image.tobytes()


def test_indexed_all_transparent_image_uses_single_transparent_slot(tmp_path):
    path = tmp_path / "source.png"
    image = Image.new("RGBA", (2, 1))
    image.putpixel((0, 0), (10, 20, 30, 0))
    image.putpixel((1, 0), (40, 50, 60, 0))
    image.save(path)
    result = apply_png_encoding(path, "indexed")
    parsed = parse_png_binary(path)
    assert result.palette_entries == 1 and result.bit_depth == 1
    assert parsed["palette"] == [(0, 0, 0)]
    assert parsed["trns"] == b"\x00"
    with Image.open(path) as decoded:
        assert decoded.convert("RGBA").tobytes() == bytes(8)


@pytest.mark.parametrize("mode", ["iccp", "srgb"])
def test_indexed_preserves_color_interpretation_chunks(tmp_path, mode):
    path = tmp_path / "source.png"
    Image.new("RGBA", (4, 4), (12, 34, 56, 255)).save(path)
    metadata = _rgb_metadata()
    if mode == "iccp":
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        metadata.insert(0, (b"iCCP", b"sRGB profile\x00\x00" + zlib.compress(profile)))
    else:
        metadata.insert(0, (b"sRGB", b"\x00"))
    _insert_metadata(path, metadata)

    result = apply_png_encoding(path, "indexed")
    parsed = parse_png_binary(path)
    assert result.applied is True and parsed["color_type"] == 3
    for chunk_type, data in metadata:
        assert parsed["chunks_by_type"][chunk_type.decode("ascii")] == [data]
    order = parsed["chunk_order"]
    assert all(order.index(chunk_type.decode("ascii")) < order.index("PLTE") for chunk_type, _ in metadata)
    with Image.open(path) as decoded:
        assert decoded.convert("RGBA").getpixel((0, 0)) == (12, 34, 56, 255)


def test_auto_replaces_baseline_only_when_indexed_is_strictly_smaller(tmp_path):
    smaller = tmp_path / "smaller.png"
    image = Image.new("RGBA", (64, 64))
    for y in range(64):
        for x in range(64):
            if (x + y) % 2 == 0:
                image.putpixel((x, y), (255, 0, 0, 255))
            elif x % 3 == 0:
                image.putpixel((x, y), (0, 255, 0, 128))
            else:
                image.putpixel((x, y), (0, 0, 0, 0))
    image.save(smaller)
    baseline_bytes = len(smaller.read_bytes())
    replaced = apply_png_encoding(smaller, "auto")
    assert replaced.applied is True and replaced.kept_reason is None
    assert matches_png(smaller.read_bytes(), image, "auto")
    assert replaced.final_bytes == replaced.candidate_bytes < replaced.baseline_bytes == baseline_bytes
    parsed = parse_png_binary(smaller)
    assert parsed["color_type"] == 3 and parsed["bit_depth"] == 2 and len(parsed["palette"]) == 3
    with Image.open(smaller) as decoded:
        assert decoded.convert("RGBA").tobytes() == image.tobytes()

    larger = tmp_path / "larger.png"
    transparent = Image.new("RGBA", (1, 1), (17, 34, 51, 0))
    transparent.save(larger)
    original = larger.read_bytes()
    kept = apply_png_encoding(larger, "auto")
    assert kept.applied is False and kept.kept_reason == "not-smaller"
    assert matches_png(larger.read_bytes(), transparent, "auto")
    assert not matches_png(larger.read_bytes(), Image.new("RGBA", transparent.size), "auto")
    assert kept.candidate_bytes > kept.baseline_bytes == len(original)
    assert larger.read_bytes() == original
    assert parse_png_binary(larger)["color_type"] == 6
    assert "kept baseline PNG" in describe_png_encoding(kept)

    forced = apply_png_encoding(larger, "indexed")
    assert forced.applied is True and forced.final_bytes > len(original)
    assert parse_png_binary(larger)["color_type"] == 3


def test_auto_keeps_the_baseline_when_indexed_has_the_same_size(tmp_path):
    baseline = tmp_path / "baseline.png"
    image = Image.new("RGBA", (2, 2))
    image.putpixel((0, 0), (17, 34, 51, 255))
    image.putpixel((1, 0), (1, 2, 3, 128))
    image.putpixel((0, 1), (4, 5, 6, 0))
    image.putpixel((1, 1), (7, 8, 9, 255))
    image.save(baseline)

    probe = tmp_path / "indexed-probe.png"
    probe.write_bytes(baseline.read_bytes())
    indexed = apply_png_encoding(probe, "indexed")
    assert indexed.applied is True
    original = baseline.read_bytes()
    padding = indexed.final_bytes - len(original) - 12
    assert padding >= 0
    extra = build_png_chunk(b"prVt", b"\0" * padding)
    assert len(original) + len(extra) == indexed.final_bytes
    baseline.write_bytes(original[:33] + extra + original[33:])
    tied = baseline.read_bytes()

    kept = apply_png_encoding(baseline, "auto")

    assert kept.applied is False and kept.kept_reason == "not-smaller"
    assert kept.candidate_bytes == kept.baseline_bytes == len(tied)
    assert baseline.read_bytes() == tied


def test_indexed_rejects_more_than_256_entries_and_auto_falls_back(tmp_path):
    path = tmp_path / "source.png"
    image = Image.new("RGBA", (257, 1))
    for x in range(257):
        image.putpixel((x, 0), (x % 256, x // 256, 0, 255))
    image.save(path)
    original = path.read_bytes()

    with pytest.raises(ToolError) as error:
        apply_png_encoding(path, "indexed")
    message = str(error.value)
    assert "257" in message and "256" in message and "losslessly" in message
    assert path.read_bytes() == original

    fallback = apply_png_encoding(path, "auto")
    assert fallback.applied is False and fallback.kept_reason == "over-256"
    assert fallback.palette_entries == 257 and fallback.bit_depth is None
    assert path.read_bytes() == original
    assert "kept baseline PNG" in describe_png_encoding(fallback)
