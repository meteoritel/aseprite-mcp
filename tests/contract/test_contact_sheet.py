"""Contact sheet geometry, title coverage and PNG results through MCP stdio."""

from base64 import b64decode
from io import BytesIO
from pathlib import Path

from PIL import Image
import pytest
from jsonschema import validate

from support import call, connected_server, digest

pytestmark = pytest.mark.contract


@pytest.fixture(scope="module")
def sheet_session():
    with connected_server(env={"ASEPRITE_PATH": "missing-aseprite-contract"}) as (send, receive):
        response = call(send, receive, "search_tools", {"query": "review_contact_sheet", "detail": "full"})
        definition, = response["structuredContent"]["data"]["tools"]

        def invoke(**options):
            return call(send, receive, "review_contact_sheet", options)

        def render(**options):
            reply = invoke(**options)
            assert not reply["isError"], reply
            validate(reply["structuredContent"], definition["outputSchema"])
            data = reply["structuredContent"]["data"]
            png, = [b64decode(block["data"]) for block in reply["content"] if block["type"] == "image"]
            with Image.open(BytesIO(png)) as image:
                assert image.size == (data["preview_width"], data["preview_height"])
                return data, image.convert("RGBA")

        def reject(**options):
            reply = invoke(**options)
            assert reply["isError"], reply
            return reply["content"][0]["text"]

        yield render, reject


def test_visible_edges_and_numbered_automatic_labels(sheet_session, tmp_path):
    render, reject = sheet_session
    dot, wide = tmp_path / "鲸鱼.png", tmp_path / "wide.png"
    red = (255, 0, 0, 255)
    Image.new("RGBA", (1, 1), red).save(dot)
    witness = Image.new("RGBA", (51, 3), "#123456")
    witness.putpixel((0, 0), (1, 2, 3, 255))
    witness.putpixel((50, 2), (4, 5, 6, 255))
    witness.save(wide)

    single, image = render(filenames=[str(dot)], scale=1)
    entry, = single["entries"]
    assert entry["label"] == "鲸鱼" and entry["display_label"] == "#1"
    assert (1, red) in image.getcolors()
    mixed, _ = render(filenames=[str(dot)], labels=["Mixed!"])
    assert mixed["entries"][0]["display_label"] == "Mixed!"
    for label in ("鲸鱼", "\U0010fffd"):
        error = reject(filenames=[str(dot)], labels=[label])
        assert "glyphs" in error and "label_font" in error

    data, image = render(filenames=[str(dot), str(wide)], labels=["A", "B"], columns=1,
                         backgrounds=["dark", "light"], scale=1)
    assert data["columns"] == 1 and (2, red) in image.getcolors()
    first, second = data["entries"]
    assert first["content_boxes"][1]["y"] < second["content_boxes"][0]["y"]
    for box in second["content_boxes"]:
        x, y = box["x"], box["y"]
        assert image.crop((x, y, x + 51, y + 3)).tobytes() == witness.tobytes()


def test_per_item_scales_and_whole_sheet_budget(sheet_session, tmp_path):
    render, reject = sheet_session
    paths = []
    sizes = [(16, 16), (32, 16), (64, 64)]
    for width, height in sizes:
        path = tmp_path / f"sprite-{width}.png"
        Image.new("RGBA", (width, height), (width, height, 7, 255)).save(path)
        paths.append(str(path))
    originals = [digest(path) for path in paths]
    assert "either scale or panel_size" in reject(filenames=paths, scale=1, panel_size=256)
    assert "panel_size >= 64" in reject(filenames=paths, panel_size=63)
    assert "distinct" in reject(filenames=paths, save_preview_to=paths[0])
    data, image = render(filenames=paths, panel_size=256)
    assert data["preview_scale"] is None
    for entry, (width, height), factor in zip(data["entries"], sizes, [16, 8, 4], strict=True):
        assert entry["effective_scale"] == factor and (entry["width"], entry["height"]) == (width, height)
        box, = entry["content_boxes"]
        assert (box["width"], box["height"]) == (256, height * factor)
        x, y = box["x"], box["y"]
        block = image.crop((x, y, x + 256, y + height * factor))
        assert block.getcolors() == [(256 * height * factor, (width, height, 7, 255))]

    options = dict(filenames=paths, backgrounds=["dark", "light"], show_grid=True, labels=["Sample " * 4] * 3)
    assert "scale=5" in reject(**options, scale=6)
    fitted, preview = render(**options, scale="auto")
    assert fitted["preview_scale"] == 5 and fitted["columns"] == 3
    assert preview.width * preview.height <= 1_048_576 and max(preview.size) <= 1152
    for entry in fitted["entries"]:
        dark, light = entry["content_boxes"]
        assert dark["x"] == light["x"] and dark["y"] < light["y"]
        assert preview.getpixel((dark["x"], dark["y"])) == (entry["width"], entry["height"], 7, 255)

    huge = tmp_path / "huge.png"
    Image.new("RGB", (600, 600)).save(huge)
    error = reject(filenames=[str(huge)], scale="auto", backgrounds=["dark", "light"])
    assert "even at 1x" in error and "Split items or backgrounds" in error
    assert [digest(path) for path in paths] == originals


def test_cjk_face_coverage_and_distinct_title_pixels(sheet_session, tmp_path):
    render, reject = sheet_session
    fonts = [Path("C:/Windows/Fonts/msyh.ttc"), Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")]
    font = next((path for path in fonts if path.is_file()), None)
    if font is None:
        pytest.skip("Needs a CJK font with a known face")
    source = tmp_path / "title.png"
    Image.new("RGB", (64, 4)).save(source)
    assert "glyphs" in reject(filenames=[str(source)], label_font=str(font), labels=["\U0010fffd"])
    labels = ["鲸鱼 Aa", "末影 Aa", "星光 Aa", "?? Aa"]
    data, image = render(filenames=[str(source)] * len(labels), labels=labels, scale=2, label_font=str(font))
    titles = set()
    for entry, label in zip(data["entries"], labels, strict=True):
        assert entry["display_label"] == label
        box, = entry["content_boxes"]
        titles.add(image.crop((box["x"], 0, box["x"] + box["width"], box["y"] - 1)).tobytes())
    assert len(titles) == len(labels)


def test_contact_sheet_wrap_reports_reason_and_fit_scale_preserves_columns(sheet_session, tmp_path):
    render, reject = sheet_session
    paths = []
    for row in ("a", "b"):
        for index in range(1, 8):
            path = tmp_path / f"{row}{index}.png"
            Image.new("RGBA", (16, 16), (30 * index, 80 if row == "a" else 180, 90, 255)).save(path)
            paths.append(str(path))

    # review_contact_sheet supports up to 12 filenames; reuse 14 slices logic via 12 items with columns=7 -> wraps at scale=12.
    # Use scale=12, columns=7, backgrounds=["dark"]: width at 7 cols is 1422 > 1152, wraps to 5 cols (1018 <= 1152).
    twelve = paths[:12]
    with Image.new("RGBA", (16, 16), (10, 20, 30, 255)) as dummy:
        pass
    wrapped, wrapped_image = render(filenames=twelve, columns=7, scale=12, backgrounds=["dark"])
    assert wrapped["columns"] == 5
    assert wrapped["requested_columns"] == 7
    assert wrapped["layout_adjustment_reason"] == "max_edge"
    assert wrapped_image.width <= 1152

    aligned, aligned_image = render(
        filenames=twelve, columns=7, scale=12, backgrounds=["dark"], overflow_policy="fit_scale",
    )
    assert aligned["columns"] == 7
    assert aligned["requested_columns"] == 7
    assert aligned["requested_scale"] == 12
    assert aligned["preview_scale"] == 9
    assert aligned["layout_adjustment_reason"] == "max_edge"
    assert aligned_image.width <= 1152
    a_first, b_first = aligned["entries"][0], aligned["entries"][7]
    assert a_first["content_boxes"][0]["x"] == b_first["content_boxes"][0]["x"]
    assert b_first["content_boxes"][0]["y"] > a_first["content_boxes"][0]["y"]

    # Confirm invalid overflow_policy is rejected cleanly at contract validation boundary.
    assert "overflow_policy" in reject(filenames=twelve, columns=7, overflow_policy="drop")
