"""Visible readback, frame analysis and review images agree with saved pixels."""

import base64
from pathlib import Path

from PIL import Image

from aseprite_mcp.tools import analysis, animation, canvas, drawing, fx, pixel_read, sprite_map
from support import call, connected_server, digest, failure, frame_image, payload, run


def test_dither_detail_preserves_transparency_alpha_and_unselected_pixels(new_sprite):
    filename = new_sprite(12, 12)
    run(sprite_map.draw_sprite_maps(filename=filename, maps=[{
        "layer_name": "ink", "frame_index": 1, "x": 5, "y": 5,
        "rows": ["A..A", "ABAA", "AAAA", "A..A"], "palette": {"A": "#123456", "B": "#00FF0080"},
    }]))
    run(drawing.draw_pixels_at(
        filename=filename, layer_name="ink", frame_index=1,
        pixels=[{"x": 4, "y": 5, "color": "#ABCDEF"}],
    ))

    receipt = payload(run(fx.draw_dither_detail(
        filename=filename, layer_name="ink", frame_index=1,
        x=5, y=5, width=4, height=4, color="#FF0000", density=0.5,
    )))
    assert receipt["layer_paths"] == [["ink"]]
    pixels = payload(run(pixel_read.get_pixels_rect(
        filename=filename, layer_name="ink", frame_index=1,
        x=5, y=5, width=4, height=4,
    )))
    actual = [
        (pixel["r"], pixel["g"], pixel["b"], pixel["a"])
        for pixel in pixels
    ]
    expected = [
        (255, 0, 0, 255), (0, 0, 0, 0), (0, 0, 0, 0), (18, 52, 86, 255),
        (18, 52, 86, 255), (255, 0, 0, 128), (18, 52, 86, 255), (255, 0, 0, 255),
        (255, 0, 0, 255), (18, 52, 86, 255), (255, 0, 0, 255), (18, 52, 86, 255),
        (18, 52, 86, 255), (0, 0, 0, 0), (0, 0, 0, 0), (255, 0, 0, 255),
    ]
    assert actual == expected
    outside = payload(run(pixel_read.get_pixel_color(
        filename=filename, layer_name="ink", frame_index=1, x=4, y=5,
    )))
    assert (outside["r"], outside["g"], outside["b"], outside["a"]) == (171, 205, 239, 255)

    run(fx.draw_dither_detail(
        filename=filename, layer_name="ink", frame_index=1,
        x=5, y=5, width=4, height=4, color="#0000FF", density=0,
    ))
    unchanged = payload(run(pixel_read.get_pixel_color(
        filename=filename, layer_name="ink", frame_index=1, x=5, y=5,
    )))
    assert (unchanged["r"], unchanged["g"], unchanged["b"], unchanged["a"]) == (255, 0, 0, 255)

    run(drawing.draw_pixels_at(
        filename=filename, layer_name="ink", frame_index=1,
        pixels=[{"x": 11, "y": 11, "color": "#123456"}],
    ))
    run(fx.draw_dither_detail(
        filename=filename, layer_name="ink", frame_index=1,
        x=11, y=11, width=2, height=2, color="#00FF00", density=1,
    ))
    edge = payload(run(pixel_read.get_pixel_color(
        filename=filename, layer_name="ink", frame_index=1, x=11, y=11,
    )))
    assert (edge["r"], edge["g"], edge["b"], edge["a"]) == (0, 255, 0, 255)

    assert "density" in failure(fx.draw_dither_detail(
        filename=filename, layer_name="ink", frame_index=1,
        x=5, y=5, width=4, height=4, color="#FF0000", density=1.1,
    ))
    assert "3 or 6 RGB hex digits" in failure(fx.draw_dither_detail(
        filename=filename, layer_name="ink", frame_index=1,
        x=5, y=5, width=4, height=4, color="#FF000080",
    ))

    run(canvas.add_layer(filename=filename, layer_name="empty"))
    before = digest(filename)
    assert "No cel" in failure(fx.draw_dither_detail(
        filename=filename, layer_name="empty", frame_index=1,
        x=0, y=0, width=1, height=1, color="#FF0000",
    ))
    assert digest(filename) == before


def test_dither_detail_uses_canvas_coordinates_for_offset_cels(new_sprite):
    filename = new_sprite(8, 8)
    run(drawing.draw_pixels_at(
        filename=filename, layer_name="ink", frame_index=1,
        pixels=[{"x": 1, "y": 1, "color": "#123456"}],
    ))
    run(animation.set_cel_position(
        filename=filename, layer_name="ink", frame_index=1, x=3, y=2,
    ))

    run(fx.draw_dither_detail(
        filename=filename, layer_name="ink", frame_index=1,
        x=4, y=3, width=1, height=1, color="#00FF00", density=1,
    ))
    moved = payload(run(pixel_read.get_pixel_color(
        filename=filename, layer_name="ink", frame_index=1, x=4, y=3,
    )))
    original = payload(run(pixel_read.get_pixel_color(
        filename=filename, layer_name="ink", frame_index=1, x=1, y=1,
    )))
    assert (moved["r"], moved["g"], moved["b"], moved["a"]) == (0, 255, 0, 255)
    assert original["a"] == 0


def test_existing_dither_pattern_keeps_its_rectangle_fill_semantics(new_sprite):
    filename = new_sprite(4, 4)
    run(fx.apply_dither_pattern(
        filename=filename, layer_name="ink", frame_index=1,
        x=0, y=0, width=4, height=4,
        color_a="#123456", color_b="#ABCDEF", density=0.5,
    ))
    pixels = payload(run(pixel_read.get_pixels_rect(
        filename=filename, layer_name="ink", frame_index=1,
        x=0, y=0, width=4, height=4,
    )))
    actual = [pixel["hex"] for pixel in pixels]
    expected = [
        "#abcdef", "#123456", "#abcdef", "#123456",
        "#123456", "#abcdef", "#123456", "#abcdef",
        "#abcdef", "#123456", "#abcdef", "#123456",
        "#123456", "#abcdef", "#123456", "#abcdef",
    ]
    assert actual == expected

    run(fx.apply_dither_gradient(
        filename=filename, layer_name="ink", frame_index=1,
        x=0, y=0, width=4, height=4,
        color_start="#000000", color_end="#FFFFFF",
    ))
    gradient = payload(run(pixel_read.get_pixels_rect(
        filename=filename, layer_name="ink", frame_index=1,
        x=0, y=0, width=4, height=4,
    )))
    assert [pixel["hex"] for pixel in gradient[:4]] == ["#000000"] * 4
    assert [pixel["hex"] for pixel in gradient[-4:]] == ["#ffffff"] * 4


def test_visible_readback_analysis_and_review_images(new_sprite, tmp_path):
    filename = new_sprite(32, 32)
    run(drawing.draw_rectangle_at(filename=filename, layer_name="bg", frame_index=1,
                                  x=0, y=0, width=32, height=32, color="#ff0000", fill=True))
    run(drawing.draw_rectangle_at(filename=filename, layer_name="fg", frame_index=1,
                                  x=0, y=0, width=16, height=32, color="#0000ff", fill=True))
    run(canvas.add_group(filename=filename, group_name="details"))
    run(canvas.add_layer(filename=filename, layer_name="highlight", group="details"))
    run(drawing.draw_rectangle_at(filename=filename, layer_name="details/highlight", frame_index=1,
                                  x=4, y=4, width=4, height=4, color="#00ff00", fill=True))
    run(animation.set_layer_visibility(filename=filename, layer_name="bg", visible=False))

    for visible in (True, False):
        run(animation.set_layer_visibility(filename=filename, layer_name="details", visible=visible))
        expected = Image.new("RGBA", (32, 32))
        expected.paste((0, 0, 255, 255), (0, 0, 16, 32))
        if visible:
            expected.paste((0, 255, 0, 255), (4, 4, 8, 8))
        assert frame_image(filename, 1, tmp_path).tobytes() == expected.tobytes()
        pixels = payload(run(pixel_read.get_composite_rect(
            filename=filename, frame_index=1, x=0, y=0, width=32, height=32,
        )))
        assert bytes(channel for p in pixels for channel in (p["r"], p["g"], p["b"], p["a"])) == expected.tobytes()

    hidden = payload(run(pixel_read.get_pixels_rect(
        filename=filename, layer_name="bg", frame_index=1, x=24, y=4, width=1, height=1,
    )))[0]
    assert (hidden["r"], hidden["g"], hidden["b"], hidden["a"]) == (255, 0, 0, 255)
    stats = payload(run(analysis.get_color_stats(filename=filename, frame_index=1)))
    assert stats["unique_colors"] == 1
    assert stats["opaque_pixels"] == 512
    assert stats["top_colors"] == [{"color": "#0000FF", "count": 512}]

    run(animation.add_frames(filename=filename, count=1, duration_ms=100))
    run(drawing.draw_pixels_at(filename=filename, layer_name="bg", frame_index=2,
                               pixels=[{"x": 24, "y": 4, "color": "#00ff00"}]))
    identical = payload(run(analysis.compare_frames(filename=filename, frame_a=1, frame_b=2)))
    assert identical["changed_pixels"] == 0
    assert "changed_bounds" not in identical
    run(drawing.draw_pixels_at(filename=filename, layer_name="fg", frame_index=2,
                               pixels=[{"x": 4, "y": 4, "color": "#00ff00"}]))
    changed = payload(run(analysis.compare_frames(filename=filename, frame_a=1, frame_b=2)))
    assert changed["changed_pixels"] == 1
    assert changed["changed_bounds"] == {"x": 4, "y": 4, "width": 1, "height": 1}

    review = tmp_path / "onion.png"
    with connected_server() as (send, receive):
        arguments = {"filename": filename, "frame_index": 2, "before": 0, "after": 0, "scale": 1}
        result = call(send, receive, "call_tool", {
            "name": "render_onion_skin", "arguments": arguments | {"output_filename": str(review)},
        })
        assert not result.get("isError"), result
        assert result["structuredContent"]["data"]["files"] == [str(review)]
        [preview] = [base64.b64decode(item["data"]) for item in result["content"] if item["type"] == "image"]
        assert preview == review.read_bytes()
        inline = call(send, receive, "call_tool", {"name": "render_onion_skin", "arguments": arguments})
        assert not inline.get("isError"), inline
        temporary = Path(inline["structuredContent"]["data"]["preview_png"])
        assert temporary.is_file()
    assert not temporary.exists()
    expected = Image.new("RGBA", (32, 32), (255, 255, 255, 255))
    expected.paste((0, 0, 255, 255), (0, 0, 16, 32))
    expected.putpixel((4, 4), (0, 255, 0, 255))
    with Image.open(review) as image:
        assert image.size == expected.size
        assert image.convert("RGBA").tobytes() == expected.tobytes()


def test_clipped_shadow_replaces_only_its_cel(tmp_path):
    filename = str(tmp_path / "quill.aseprite")
    with connected_server() as (send, receive):
        def invoke(tool_name, **arguments):
            reply = call(send, receive, tool_name, arguments)
            assert not reply["isError"], reply
            return reply["structuredContent"]["data"]

        invoke("create_canvas", filename=filename, width=8, height=8, initial_layers=["body", "quill"])
        invoke("draw_sprite_maps", maps=[
            {"layer_name": "body", "frame_index": 1, "x": 3, "y": 3, "rows": ["M.M"], "palette": {"M": "#ffffff80"}},
            {"layer_name": "quill", "frame_index": 1, "x": 2, "y": 2, "rows": ["OO"], "palette": {"O": "#ffffffff"}},
        ])
        arguments = {"layer_name": ["quill"], "frame_index": 1, "shadow_layer": "shadow",
                     "dx": 1, "dy": 1, "color": "#12345680", "clip_to_layer": ["body"]}
        receipt = invoke("call_tool", name="drop_shadow", arguments=arguments)
        assert receipt["layer_paths"] == [["shadow"]]
        assert [layer["name"] for layer in invoke("get_sprite_info")["layers"]] == ["body", "shadow", "quill"]
        shadow = invoke("call_tool", name="get_pixel_color", arguments=dict(layer_name="shadow", frame_index=1, x=3, y=3))
        assert (shadow["r"], shadow["g"], shadow["b"], shadow["a"]) == (18, 52, 86, 64)
        assert invoke("call_tool", name="get_pixel_color", arguments=dict(layer_name="shadow", frame_index=1, x=4, y=3))["a"] == 0
        source_region = {"layer_name": "quill", "width": 8, "height": 8}
        before = invoke("get_sprite_map", **source_region)
        invoke("call_tool", name="drop_shadow", arguments=arguments | {"dx": -8})
        report = invoke("review_frame", frame_index=1, layer_names=[["shadow"]], grid_mode="none")
        assert report["cels"][0]["status"] == "missing_cel"
        assert invoke("get_sprite_map", **source_region) == before


def test_outline_distinguishes_a_three_sided_notch_from_outer_edges_and_holes(new_sprite):
    filename = new_sprite(7, 7)
    rows = [".X.X...", ".XXX...", ".......", ".....X.", "....X.X", ".....X."]
    for layer in ("regular", "soft"):
        run(sprite_map.draw_sprite_maps(filename=filename, maps=[{
            "layer_name": layer, "frame_index": 1, "rows": rows, "palette": {"X": "#ffffff"},
        }]))
    run(fx.outline_cel(filename, layer_name="regular", frame_index=1))
    run(fx.outline_cel(filename, layer_name="soft", frame_index=1, inner_notch_color="#78889880"))

    def color(layer, x, y):
        pixel = payload(run(pixel_read.get_pixel_color(filename=filename, layer_name=layer, frame_index=1, x=x, y=y)))
        return pixel["hex"].lower(), pixel["a"]

    assert color("regular", 2, 0) == ("#000000", 255)
    assert color("soft", 2, 0) == ("#788898", 128)
    assert color("soft", 5, 4) == ("#000000", 255)
    assert color("soft", 0, 0) == ("#000000", 255)


def test_geometry_batch_matches_ordered_single_operations_and_rolls_back(tmp_path):
    batch, single = (tmp_path / f"{name}.aseprite" for name in ("batch", "single"))
    def points(*pairs):
        return [{"x": x, "y": y} for x, y in pairs]

    operations = [
        {"kind": "polygon", "points": points((1, 1), (10, 1), (6, 10)), "color": "#112233", "fill": True},
        {"kind": "path", "points": points((11, 3), (6, 3), (4, 7)), "color": "#CC8844", "thickness": 2},
        {"kind": "path", "points": points((-100_000_000, 5), (100_000_000, 5)), "color": "#00cc00"},
    ]
    operations = [op | {"layer_name": "ink"} for op in operations]
    with connected_server() as (send, receive):
        def invoke(tool_name, **arguments):
            reply = call(send, receive, tool_name, arguments)
            assert not reply["isError"], reply
            return reply["structuredContent"]["data"]

        for filename in (batch, single):
            invoke("create_canvas", filename=str(filename), width=12, height=12)
        for op in operations:
            invoke("call_tool", name="draw_geometry", arguments={
                "filename": str(single), "frame_index": 1, "operations": [op],
            })
        arguments = {"filename": str(batch), "frame_index": 1, "operations": operations}
        assert invoke("call_tool", name="draw_geometry", arguments=arguments)["layer_paths"] == [["ink"]]
        committed = digest(batch)
        failed = call(send, receive, "call_tool", {"name": "draw_geometry", "arguments": arguments | {
            "operations": [operations[0] | {"color": "#ff0000"}, operations[1] | {"layer_name": ["missing", "leaf"]}],
        }})
        assert failed["isError"] and "operations[1]" in failed["content"][0]["text"]
        assert digest(batch) == committed

        invoke("add_frames", filename=str(batch), count=1)
        invoke("call_tool", name="draw_ellipse_at", arguments={
            "filename": str(batch), "frame_index": 2, "layer_name": "ink", "center_x": 6, "center_y": 6,
            "radius_x": 3, "radius_y": 3, "color": "#ff0000", "fill": True,
        })
        png = tmp_path / "circle.png"
        invoke("export_frame", filename=str(batch), frame_index=2, output_filename=str(png))
        with Image.open(png) as image:
            assert image.convert("RGBA").getpixel((6, 6)) == (255, 0, 0, 255)
    actual = frame_image(batch, 1, tmp_path)
    assert actual.tobytes() == frame_image(single, 1, tmp_path).tobytes()
    assert [actual.getpixel((x, 5)) for x in range(12)] == [(0, 204, 0, 255)] * 12
    assert actual.getpixel((6, 2)) == (204, 136, 68, 255)
