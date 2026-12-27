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
    assert "scale=12" in reject(**options, scale=13)
    fitted, preview = render(**options, scale="auto")
    assert fitted["preview_scale"] == 12 and fitted["columns"] == 3
    assert preview.width * preview.height <= 4_194_304 and max(preview.size) <= 2560
    for entry in fitted["entries"]:
        dark, light = entry["content_boxes"]
        assert dark["x"] == light["x"] and dark["y"] < light["y"]
        assert preview.getpixel((dark["x"], dark["y"])) == (entry["width"], entry["height"], 7, 255)

    huge = tmp_path / "huge.png"
    Image.new("RGB", (1300, 1300)).save(huge)
    error = reject(filenames=[str(huge)], scale="auto", backgrounds=["dark", "light"])
    assert "even at 1x" in error and "Split items or backgrounds" in error
    assert "max_edge=2560" in error and "max_pixels=4194304" in error and "fit_scale" in error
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
            Image.new("RGBA", (32, 32), (30 * index, 80 if row == "a" else 180, 90, 255)).save(path)
            paths.append(str(path))

    # 12 items of 32x32 at scale=12, columns=7: width is ~2766 > 2560, wraps to 6 cols; fit_scale lowers scale.
    twelve = paths[:12]
    wrapped, wrapped_image = render(filenames=twelve, columns=7, scale=12, backgrounds=["dark"])
    assert wrapped["columns"] == 6
    assert wrapped["requested_columns"] == 7
    assert wrapped["layout_adjustment_reason"] == "max_edge"
    assert wrapped_image.width <= 2560

    aligned, aligned_image = render(
        filenames=twelve, columns=7, scale=12, backgrounds=["dark"], overflow_policy="fit_scale",
    )
    assert aligned["columns"] == 7
    assert aligned["requested_columns"] == 7
    assert aligned["requested_scale"] == 12
    assert aligned["preview_scale"] == 11
    assert aligned["layout_adjustment_reason"] == "max_edge"
    assert aligned_image.width <= 2560
    a_first, b_first = aligned["entries"][0], aligned["entries"][7]
    assert a_first["content_boxes"][0]["x"] == b_first["content_boxes"][0]["x"]
    assert b_first["content_boxes"][0]["y"] > a_first["content_boxes"][0]["y"]

    # Confirm invalid overflow_policy is rejected cleanly at contract validation boundary.
    assert "overflow_policy" in reject(filenames=twelve, columns=7, overflow_policy="drop")


def test_contact_sheet_large_renders_downscale_and_bare_font_name(sheet_session, tmp_path):
    render, reject = sheet_session
    sheets = []
    for index in range(9):
        path = tmp_path / f"model-{index}.png"
        Image.new("RGBA", (983, 376), (40 + index * 20, 90, 140, 255)).save(path)
        sheets.append(str(path))

    # 4 standard 983x376 model sheets now fit 2x2 at 1x under the 2560 / 4MP contact-sheet budget.
    quad, quad_img = render(filenames=sheets[:4], columns=2, scale=1, backgrounds=["#22262B"])
    assert quad["columns"] == 2 and quad["preview_scale"] == 1
    assert quad_img.width <= 2560 and quad_img.width * quad_img.height <= 4_194_304

    # 9 sheets in 3x3 exceed 2560 at 1x -> fit_scale automatically downscales cleanly below 1x.
    nine, nine_img = render(
        filenames=sheets, columns=3, scale=1, backgrounds=["#22262B"], overflow_policy="fit_scale",
    )
    assert nine["columns"] == 3
    assert isinstance(nine["preview_scale"], float) and 0.1 <= nine["preview_scale"] < 1.0
    assert nine["layout_adjustment_reason"] == "max_edge"
    assert nine_img.width <= 2560 and nine_img.width * nine_img.height <= 4_194_304

    # Explicit fractional downscale works, while non-integer upscales and show_grid with <1x are rejected.
    half, _ = render(filenames=sheets[:4], columns=2, scale=0.5, backgrounds=["#22262B"])
    assert half["preview_scale"] == 0.5
    assert half["entries"][0]["content_boxes"][0]["width"] == round(983 * 0.5)
    assert "scale" in reject(filenames=sheets[:2], scale=1.5)
    assert "scale" in reject(filenames=sheets[:2], scale=5.0)
    assert "show_grid requires scale >= 1" in reject(filenames=sheets[:2], scale=0.5, show_grid=True)

    # Bare system font filename (e.g. msyh.ttc) resolves without needing the full Windows path.
    if Path("C:/Windows/Fonts/msyh.ttc").is_file():
        labeled, _ = render(filenames=sheets[:2], labels=["换鞋凳", "玄关柜"], scale=0.25, label_font="msyh.ttc")
        assert [entry["display_label"] for entry in labeled["entries"]] == ["换鞋凳", "玄关柜"]


def test_contact_sheet_panel_size_downscales_with_fit_scale(sheet_session, tmp_path):
    render, reject = sheet_session
    large = tmp_path / "chair_480.png"
    small = tmp_path / "swatch_64.png"
    Image.new("RGBA", (480, 480), (40, 120, 90, 255)).save(large)
    Image.new("RGBA", (64, 64), (180, 140, 60, 255)).save(small)

    # Default wrap policy protects pixel art at >=1x and suggests fit_scale for oversized items.
    wrap_error = reject(filenames=[str(large), str(small)], panel_size=300)
    assert "panel_size >= 480" in wrap_error and "fit_scale" in wrap_error
    assert "show_grid requires scale >= 1" in reject(
        filenames=[str(large)], panel_size=300, overflow_policy="fit_scale", show_grid=True,
    )
    assert "panel_size >= 48" in reject(
        filenames=[str(large)], panel_size=40, overflow_policy="fit_scale",
    )

    # fit_scale downscales oversized renders into panel_size while keeping smaller sprites at whole-number scales.
    data, image = render(
        filenames=[str(large), str(small)],
        labels=["Chair", "Swatch"],
        panel_size=300,
        columns=2,
        overflow_policy="fit_scale",
        backgrounds=["#FFFFFF"],
    )
    assert data["columns"] == 2 and data["preview_scale"] is None
    chair_entry, swatch_entry = data["entries"]
    assert chair_entry["effective_scale"] == pytest.approx(300 / 480)
    assert chair_entry["content_boxes"][0]["width"] == 300 and chair_entry["content_boxes"][0]["height"] == 300
    assert swatch_entry["effective_scale"] == 4
    assert swatch_entry["content_boxes"][0]["width"] == 256 and swatch_entry["content_boxes"][0]["height"] == 256
    assert image.width <= 2560 and image.height <= 2560
