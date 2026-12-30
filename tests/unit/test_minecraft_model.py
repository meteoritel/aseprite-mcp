"""Java cuboids, UV orientation, Alpha compositing and publication rules."""

import json
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
import pytest

from aseprite_mcp.core.minecraft.custom_block import (
    ElementRotation, ModelElementSpec, TextureSlotBinding, build_uv_mappings, collect_model_diagnostics, plan_model,
)
from aseprite_mcp.core.minecraft.geometry import Rotation, automatic_uv, build_element_quads
from aseprite_mcp.core.minecraft.render import FACE_CAMERAS, OrthoCamera, render_quad_scene, texture_bytes
from aseprite_mcp.core.minecraft.version import resolve_minecraft_version
from aseprite_mcp.tools.export import export_minecraft_model
from scripts.update_minecraft_versions import merge_release_versions
from support import run

pytestmark = pytest.mark.unit


def test_stair_projection_and_clamping():
    stairs = plan_model("1.21.1", "stairs", None, None, "auto_relative")
    bottom, front, upper = [
        {face.quad.direction: face for face in element.faces} for element in stairs.elements
    ]
    assert bottom["west"].uv == (0, 8, 8, 16)
    assert front["west"].uv == (8, 8, 16, 16)
    assert upper["west"].uv == (0, 0, 8, 8)
    assert upper["east"].uv == (8, 0, 16, 8)
    assert "up" not in bottom and "down" not in upper
    assert front["up"].cullface is None and upper["up"].cullface == "up"
    assert upper["south"].cullface is None
    start, end = (-3, 2, 1), (6, 7, 4)
    assert automatic_uv(start, end, "north", "auto_relative") == (7, 9, 16, 14)
    assert automatic_uv(start, end, "down", "auto_relative") == (0, 12, 9, 15)
    assert automatic_uv(start, end, "up", "auto_size") == (0, 0, 9, 3)
    assert automatic_uv(start, end, "up", "stretch") == (0, 0, 16, 16)
    assert automatic_uv((-16, 0, 0), (32, 16, 16), "south", "auto_relative") == (0, 0, 16, 16)


def test_rotated_automatic_uv_keeps_the_shared_edge_and_density():
    pieces = [
        ModelElementSpec.model_validate({
            "from": [left, 4, 16], "to": [left + 6, 8, 16],
            "faces": {"north": None, "south": {"rotation": 90}},
        })
        for left in (2, 8)
    ]
    plan = plan_model("1.21.1", None, pieces, None, "auto_relative")
    left, right = (element.faces[0] for element in plan.elements)
    assert left.uv == (8, 8, 12, 14)
    assert right.uv == (8, 2, 12, 8)
    assert left.quad.uvs[3] == right.quad.uvs[0]
    assert left.quad.uvs[2] == right.quad.uvs[1]
    summary = build_uv_mappings(plan.elements, {"all": (16, 16)})["all"]
    assert not summary.has_overlapping_uv
    for face in summary.faces:
        assert face.cullface == "south"
        assert face.texel_density_x == face.texel_density_y == 1


def test_coplanar_overlap_excludes_rotated_edge_contact_and_collapsed_uv_has_no_area():
    def panel(x, y, width, uv):
        return ModelElementSpec.model_validate({
            "from": [x, y, 8], "to": [x + width, y + width, 8],
            "rotation": {"z": 45, "origin": [8, 8, 8]},
            "faces": {"north": None, "south": {"uv": uv}},
        })

    # The first two panels meet along a diagonal. Only the inset overlaps a surface.
    plan = plan_model("1.21.1", None, [
        panel(0, 0, 4, [0, 0, 4, 4]), panel(4, 0, 4, [4, 0, 8, 4]), panel(5, 1, 2, [1, 1, 1, 3]),
    ], None, "auto_size")
    mappings = build_uv_mappings(plan.elements, {"all": (16, 16)})
    assert not mappings["all"].has_overlapping_uv
    findings = {item.code: item for item in collect_model_diagnostics(plan, mappings)}
    assert "elements[1].south and elements[2].south" in findings["coplanar_faces"].message
    assert findings["collapsed_uv"].slot == "all"
    assert "elements[2].south" in findings["collapsed_uv"].message


def test_thin_glass_and_transformed_face_geometry():
    frame = plan_model("1.21.1", "framed_glass", None, None, "auto_relative")
    glass = frame.elements[-1]
    assert {face.quad.direction for face in glass.faces} == {"north", "south"}
    assert all(face.cullface is None for face in glass.faces)
    box = ModelElementSpec.model_validate({
        "from": [2, 0, 2], "to": [14, 16, 14], "rotation": {"x": 22.5, "rescale": True},
        "faces": {"up": {"rotation": 90}, "north": None},
    })
    lamp = plan_model("1.21.1", None, [box], None, "auto_relative").elements[0]
    assert lamp.rotation.origin == (8, 8, 8)
    assert all(face.cullface is None for face in lamp.faces)
    top = lamp.faces[0].quad
    assert top.vertices[0] == pytest.approx((2, 16 + 6 * (2**0.5 - 1), 2 + 8 * (2**0.5 - 1)))
    assert top.uvs[0] == (2/16, 14/16)
    assert top.normal == pytest.approx((0, 0.92387953, 0.38268343))
    assert Rotation((90, 90, 90), (0, 0, 0)).transform((1, 2, 3)) == pytest.approx((3, 2, -1))
    rotated = ModelElementSpec(rotation=ElementRotation(z=90))
    cube = plan_model("1.21.11", None, [rotated], None, "auto_relative").elements[0]
    assert cube.faces[0].cullface == "west"
    with pytest.raises(ToolError, match="rescale"):
        plan_model("1.21.11", None, [ModelElementSpec(rotation=ElementRotation(x=90, rescale=True))], None, "stretch")


@pytest.mark.parametrize("direction,shade,factor", [
    ("down", True, 0.5), ("east", True, 0.6), ("south", True, 0.8),
    ("up", True, 1.0), ("south", False, 1.0),
])
def test_face_shading_preserves_channel_rounding_and_alpha(direction, shade, factor):
    quad, = build_element_quads((0, 0, 0), (16, 16, 16), {direction: (0, 0, 16, 16)}, shade=shade)
    ramp = Image.frombytes("L", (16, 16), bytes(range(256))).convert("RGBA")
    ramp.putalpha(127)
    image = render_quad_scene(
        [], translucent_items=[(quad, texture_bytes(ramp))],
        camera=OrthoCamera.from_angles(*FACE_CAMERAS[direction]), target=(8, 8, 8),
        width=16, height=16, px_per_unit=1, alpha_cutoff=0.1, background=(0, 0, 0, 0),
    )
    expected = bytes(int(channel * factor + 0.5) for channel in range(256))
    for band in "RGB":
        assert image.getchannel(band).tobytes() == expected
    assert image.getchannel("A").getextrema() == (127, 127)


def test_translucent_sort_depth_cutout_and_shared_edges():
    def plane(z, color, left=0, right=16):
        quad, = build_element_quads((left, 0, z), (right, 16, z), {"south": (0, 0, 16, 16)})
        return quad, texture_bytes(Image.new("RGBA", (1, 1), color))

    image = render_quad_scene(
        [plane(10, (0, 255, 0, 255), 0, 4), plane(5, (255, 255, 255, 255), 4, 8),
         plane(12, (255, 255, 0, 0))],
        translucent_items=[plane(8, (255, 0, 0, 128)), plane(3, (0, 0, 255, 128))],
        camera=OrthoCamera.from_angles(0, 0), target=(8, 8, 8), width=16, height=16, px_per_unit=1,
        alpha_cutoff=0.1, background=(0, 0, 0, 0),
    )
    assert image.getpixel((2, 2)) == (0, 255, 0, 255)
    assert image.getpixel((5, 5)) == (255, 127, 127, 255)
    assert image.crop((8, 0, 16, 16)).getcolors() == [(128, (170, 0, 85, 192))]


def test_version_capabilities_and_update_preserve_verification():
    with pytest.raises(ToolError, match="1.21.6"):
        resolve_minecraft_version(feature="model").validate_rotation((0, 12, 0))
    resolve_minecraft_version("1.21.6", feature="model").validate_rotation((0, 12, 0))
    for angles in ((46, 0, 0), (0, 15, 10)):
        with pytest.raises(ToolError, match="1.21.11"):
            resolve_minecraft_version("1.21.10", feature="model").validate_rotation(angles)
    assert resolve_minecraft_version("26.3", feature="model").resource_pack_minor == 1
    assert resolve_minecraft_version("26.4.1", feature="model").resource_pack_format == 104
    merged = merge_release_versions(
        {"versions": {"26.3": {"verified": ["model", "texture_object"]}}},
        [{"id": "26.3", "pack_version": {"resource_major": 97, "resource_minor": 1}},
         {"id": "26.4", "pack_version": {"resource_major": 104}}],
    )
    assert merged["versions"]["26.3"] == {
        "resource_pack_format": 97, "resource_pack_minor": 1, "verified": ["model", "texture_object"],
    }
    assert merged["versions"]["26.4"]["verified"] == []


@pytest.mark.parametrize("version,loader", [
    ("1.21.1", "vanilla"), ("1.21.1", "fabric"), ("1.21.1", "neoforge"),
    ("1.21.11", "vanilla"), ("26.1", "vanilla"),
])
def test_model_publication(tmp_path, version, loader):
    source = tmp_path / "window.png"
    image = Image.new("RGBA", (2, 2))
    image.putdata([(32, 64, 128, alpha) for alpha in (1, 95, 192, 255)])
    image.save(source)
    root = tmp_path / "resources"
    modern = version != "1.21.1"
    box = ModelElementSpec.model_validate({
        "from": [2, 2, 2], "to": [14, 14, 14], "rotation": {"x": 10, "z": 60} if modern else {"z": 45},
        "faces": {"up": None, "north": {"uv": [16, 16, 0, 0], "rotation": 270}},
    })
    args = dict(
        filename=str(source), block_id="demo:building/window", output_directory=str(root), elements=[box],
        minecraft_version=version, mod_loader=loader, png_encoding="indexed", blockstate="facing",
        textures={"all": TextureSlotBinding(force_translucent=version == "26.1")},
    )
    preview = run(export_minecraft_model(**args, dry_run=True)).data
    assert not root.exists() and all(change.status == "created" for change in preview.changes)
    receipt = run(export_minecraft_model(**args)).data
    document = json.loads(Path(receipt.model_file).read_text())
    assert document.get("render_type") == ("minecraft:translucent" if loader == "neoforge" else None)
    if loader == "fabric":
        assert any("BlockRenderLayerMap" in hint for hint in receipt.rendering_hints)
    texture = "demo:block/building/window"
    expected = {"sprite": texture, "force_translucent": True} if version == "26.1" else texture
    assert document["textures"] == {"all": expected, "particle": "#all"}
    element, = document["elements"]
    assert element["rotation"] == {"origin": [8, 8, 8], **(
        {"x": 10, "z": 60} if modern else {"axis": "z", "angle": 45}
    )}
    assert "up" not in element["faces"]
    assert element["faces"]["south"] == {"texture": "#all"}
    assert element["faces"]["north"] == {"texture": "#all", "uv": [16, 16, 0, 0], "rotation": 270}
    states = json.loads(Path(receipt.blockstate_file).read_text())["variants"]
    assert [states["facing=" + name].get("y", 0) for name in ("north", "east", "south", "west")] == [0, 90, 180, 270]
    path = Path(receipt.textures["all"].texture_file)
    assert b"PLTE" in path.read_bytes() and b"tRNS" in path.read_bytes()
    with Image.open(path) as png:
        assert png.convert("RGBA").tobytes() == image.tobytes()
    assert not run(export_minecraft_model(**args)).data.files
    changed = run(export_minecraft_model(**args, uv_mode="stretch", dry_run=True)).data
    assert [c.path for c in changed.changes if c.status == "conflict"] == [receipt.model_file]


def test_dry_run_checks_alpha_palette_capacity(tmp_path):
    source = tmp_path / "many.png"
    image = Image.new("RGBA", (17, 17))
    image.putdata([(i // 255, 1, 2, 1 + i % 255) for i in range(289)])
    image.save(source)
    with pytest.raises(ToolError, match="256"):
        run(export_minecraft_model(
            filename=str(source), block_id="demo:many", output_directory=str(tmp_path / "out"),
            png_encoding="indexed", dry_run=True,
        ))
    assert not (tmp_path / "out").exists()


def test_uv_mappings_texel_density_mixed_diagnostics_and_multiblock(tmp_path):
    from aseprite_mcp.tools.review import review_minecraft_model

    tex_16 = tmp_path / "mat16.png"
    Image.new("RGBA", (16, 16), (200, 160, 90, 255)).save(tex_16)

    # Report repro: 2x10 narrow leg and 16x14 cushion both stretched across full 16x16 texture.
    leg = ModelElementSpec.model_validate({
        "from": [0, 0, 0], "to": [2, 10, 2],
        "faces": {"south": {"uv": [0, 0, 16, 16]}},
    })
    cushion = ModelElementSpec.model_validate({
        "from": [0, 10, 0], "to": [16, 14, 14],
        "faces": {"up": {"uv": [0, 0, 16, 16]}, "south": {"uv": [0, 0, 15.5, 4], "rotation": 90}},
    })
    summary_only = run(review_minecraft_model(filename=str(tex_16), elements=[leg, cushion], uv_mode="stretch")).data
    assert summary_only.uv_mappings["all"].face_count == 12
    assert summary_only.uv_mappings["all"].faces is None

    reviewed = run(review_minecraft_model(
        filename=str(tex_16), elements=[leg, cushion], uv_mode="stretch", uv_detail="full",
    )).data
    faces = {(f.element_index, f.direction): f for f in reviewed.uv_mappings["all"].faces}

    leg_south = faces[(0, "south")]
    assert (leg_south.face_width, leg_south.face_height) == (2.0, 10.0)
    assert (leg_south.sample_width_px, leg_south.sample_height_px) == (16.0, 16.0)
    assert (leg_south.texel_density_x, leg_south.texel_density_y) == (8.0, 1.6)
    assert leg_south.texel_aspect_ratio == 5.0

    # 90-degree UV rotation swaps u and v spans across face width and height.
    cushion_south = faces[(1, "south")]
    assert (cushion_south.face_width, cushion_south.face_height) == (16.0, 4.0)
    assert (cushion_south.sample_width_px, cushion_south.sample_height_px) == (4.0, 15.5)

    diag_by_code = {item.code: item for item in reviewed.diagnostics}
    assert diag_by_code["non_square_texels"].level == "warning"
    assert diag_by_code["mixed_texel_density"].level == "warning"
    assert diag_by_code["mixed_texel_density"].slot == "model"
    assert diag_by_code["subpixel_uv"].level == "info"

    # Multiblock 2-block model (-16..32) with per-slot png_path (32x32 + 16x16) achieves uniform 1.0 texel density.
    sofa_png = tmp_path / "sofa32.png"
    leg_png = tmp_path / "leg16.png"
    Image.new("RGBA", (32, 32), (80, 120, 160, 255)).save(sofa_png)
    Image.new("RGBA", (16, 16), (180, 140, 60, 255)).save(leg_png)
    multiblock_elements = [
        ModelElementSpec.model_validate({
            "from": [0, 0, 0], "to": [32, 16, 16], "texture": "body",
            "faces": {
                "south": {"uv": [0, 0, 16, 8]},
                "north": {"uv": [0, 0, 16, 8]},
                "east": {"uv": [0, 0, 8, 8]},
                "west": {"uv": [0, 0, 8, 8]},
                "up": {"uv": [0, 0, 16, 8]},
                "down": {"uv": [0, 0, 16, 8]},
            },
        }),
        ModelElementSpec.model_validate({
            "from": [0, -8, 0], "to": [2, 0, 2], "texture": "leg",
            "faces": {
                "south": {"uv": [0, 0, 2, 8]},
                "north": {"uv": [0, 0, 2, 8]},
                "east": {"uv": [0, 0, 2, 8]},
                "west": {"uv": [0, 0, 2, 8]},
                "up": None,
                "down": {"uv": [0, 0, 2, 2]},
            },
        }),
    ]
    slot_bindings = {
        "body": TextureSlotBinding(png_path=str(sofa_png)),
        "leg": TextureSlotBinding(png_path=str(leg_png)),
    }
    mb_out = run(review_minecraft_model(
        elements=multiblock_elements,
        textures=slot_bindings,
        views=["south"],
        include_default_corners=False,
        bare=True,
        panel_size=128,
        backgrounds=["transparent"],
        uv_detail="full",
    ))
    assert mb_out.data.source_kind == "png"
    assert mb_out.data.diagnostics == []
    assert all(
        face.texel_density_x == 1.0 and face.texel_density_y == 1.0 and face.texel_aspect_ratio == 1.0
        for summary in mb_out.data.uv_mappings.values()
        for face in summary.faces
    )
    # Verify multiblock camera centers symmetrically on the 32-wide model instead of locking to (8,8,8).
    with Image.open(mb_out.data.previews[0].preview_png) as rendered:
        assert rendered.size == (128, 128)
        bbox = rendered.getbbox()
        assert bbox is not None
        left_margin = bbox[0]
        right_margin = 128 - bbox[2]
        assert abs(left_margin - right_margin) <= 2

    # Per-slot png_path works in export_minecraft_model without filename and rejects input/output collisions.
    export_root = tmp_path / "pack"
    exported = run(export_minecraft_model(
        block_id="demo:double_sofa",
        output_directory=str(export_root),
        elements=multiblock_elements,
        textures=slot_bindings,
    )).data
    assert exported.source_kind == "png"
    assert Path(exported.textures["body"].texture_file).is_file()
    assert Path(exported.textures["leg"].texture_file).is_file()
    with pytest.raises(ValueError, match="png_path"):
        TextureSlotBinding(png_path=str(sofa_png), slice_name="body")
    with pytest.raises(ToolError, match="Publication requires distinct paths"):
        run(export_minecraft_model(
            block_id="demo:double_sofa",
            output_directory=str(export_root),
            elements=multiblock_elements,
            textures={
                "body": TextureSlotBinding(png_path=exported.textures["body"].texture_file),
                "leg": TextureSlotBinding(png_path=str(leg_png)),
            },
        ))


def test_review_minecraft_model_corner_views_bare_mode_and_panels(tmp_path):
    from aseprite_mcp.tools.review import review_minecraft_model

    north_png = tmp_path / "north.png"
    south_png = tmp_path / "south.png"
    side_png = tmp_path / "side.png"
    Image.new("RGBA", (16, 16), (255, 0, 0, 255)).save(north_png)
    Image.new("RGBA", (16, 16), (0, 255, 0, 255)).save(south_png)
    Image.new("RGBA", (16, 16), (0, 0, 255, 255)).save(side_png)
    cube = [ModelElementSpec.model_validate({
        "from": [0, 0, 0], "to": [16, 16, 16], "texture": "side",
        "faces": {"north": {"texture": "north"}, "south": {"texture": "south"}},
    })]
    bindings = {
        "north": TextureSlotBinding(png_path=str(north_png)),
        "south": TextureSlotBinding(png_path=str(south_png)),
        "side": TextureSlotBinding(png_path=str(side_png)),
    }

    with pytest.raises(ToolError, match="include_default_corners=false"):
        run(review_minecraft_model(elements=cube, textures=bindings, include_default_corners=False))

    bare = run(review_minecraft_model(
        elements=cube,
        textures=bindings,
        views=["ne_above", "se_above"],
        include_default_corners=False,
        bare=True,
        panel_size=128,
        backgrounds=["#384048"],
    )).data
    page, = bare.previews
    assert (page.width, page.height) == (256, 128)
    assert page.views == ["NE / above", "SE / above"]
    assert [(p.view, p.x, p.y, p.width, p.height, p.background) for p in page.panels] == [
        ("ne_above", 0, 0, 128, 128, "#384048"),
        ("se_above", 128, 0, 128, 128, "#384048"),
    ]
    with Image.open(page.preview_png) as img:
        ne_colors = {px[:3] for _, px in img.crop((0, 0, 128, 128)).getcolors()}
        se_colors = {px[:3] for _, px in img.crop((128, 0, 256, 128)).getcolors()}
        # NE/above sees north (red shaded by 0.8 = 204,0,0), SE/above sees south (green 0,204,0).
        assert (204, 0, 0) in ne_colors and (0, 204, 0) not in ne_colors
        assert (0, 204, 0) in se_colors and (204, 0, 0) not in se_colors

    # Standard chrome layout + uv_overlay both report exact panel pixel rectangles.
    framed = run(review_minecraft_model(
        elements=cube,
        textures=bindings,
        views=["ne_above", "north"],
        include_default_corners=False,
        backgrounds=["dark", "light"],
        uv_overlay=True,
    )).data
    views_page, uv_page = framed.previews
    assert len(views_page.panels) == 4
    assert {p.background for p in views_page.panels} == {"dark", "light"}
    with Image.open(views_page.preview_png) as img:
        for panel in views_page.panels:
            assert 0 <= panel.x < panel.x + panel.width <= img.width
            assert 0 <= panel.y < panel.y + panel.height <= img.height
            # Corner pixel of each view tile matches its background color.
            expected_rgb = (24, 24, 27) if panel.background == "dark" else (240, 240, 240)
            assert img.getpixel((panel.x, panel.y))[:3] == expected_rgb
    assert [p.view for p in uv_page.panels] == ["uv:side", "uv:north", "uv:south"]
    with Image.open(uv_page.preview_png) as uv_img:
        for panel in uv_page.panels:
            assert 0 <= panel.x < panel.x + panel.width <= uv_img.width
            assert 0 <= panel.y < panel.y + panel.height <= uv_img.height


def test_front_facing_blockstate_cameras_and_diagnostic_aggregation(tmp_path):
    from aseprite_mcp.core.minecraft.custom_block_render import CameraAngleSpec
    from aseprite_mcp.tools.review import review_minecraft_model

    north_png = tmp_path / "north.png"
    south_png = tmp_path / "south.png"
    side_png = tmp_path / "side.png"
    Image.new("RGBA", (16, 16), (255, 0, 0, 255)).save(north_png)
    Image.new("RGBA", (16, 16), (0, 255, 0, 255)).save(south_png)
    Image.new("RGBA", (16, 16), (0, 0, 255, 255)).save(side_png)
    cube = [ModelElementSpec.model_validate({
        "from": [0, 0, 0], "to": [16, 16, 16], "texture": "side",
        "faces": {"north": {"texture": "north"}, "south": {"texture": "south"}},
    })]
    bindings = {
        "north": TextureSlotBinding(png_path=str(north_png)),
        "south": TextureSlotBinding(png_path=str(south_png)),
        "side": TextureSlotBinding(png_path=str(side_png)),
    }

    # front_facing="south" aims front / front_right_3q at the green south face, while custom_views works standalone.
    south_review = run(review_minecraft_model(
        elements=cube,
        textures=bindings,
        front_facing="south",
        views=["front", "front_right_3q"],
        custom_views=[CameraAngleSpec(azimuth=18, elevation=12, label="gentle")],
        include_default_corners=False,
        bare=True,
        panel_size=96,
        backgrounds=["transparent"],
    )).data
    assert south_review.front_facing == "south"
    page, = south_review.previews
    assert [panel.view for panel in page.panels] == ["front", "front_right_3q", "custom:1"]
    assert [panel.label for panel in page.panels] == ["Front (S)", "Front-Right 3/4 (S)", "gentle"]
    with Image.open(page.preview_png) as img:
        front_colors = {px[:3] for _, px in img.crop((0, 0, 96, 96)).getcolors() if px[3] > 0}
        assert front_colors == {(0, 204, 0)}

    # Custom views alone satisfy include_default_corners=False without requiring preset views.
    custom_only = run(review_minecraft_model(
        elements=cube,
        textures=bindings,
        custom_views=[CameraAngleSpec(azimuth=180, elevation=0)],
        include_default_corners=False,
        bare=True,
        panel_size=64,
        backgrounds=["transparent"],
    )).data
    assert custom_only.previews[0].views == ["az180 el0"]

    # blockstate="facing" compensates for front_facing and records the mapping in rendering_hints.
    pack = tmp_path / "pack_south"
    exported = run(export_minecraft_model(
        block_id="demo:cabinet",
        output_directory=str(pack),
        elements=cube,
        textures=bindings,
        front_facing="south",
        blockstate="facing",
    )).data
    assert exported.front_facing == "south"
    assert exported.uv_mappings["side"].faces is None
    assert any("front faces south" in hint for hint in exported.rendering_hints)
    state_doc = json.loads(Path(exported.blockstate_file).read_text(encoding="utf-8"))
    assert state_doc["variants"] == {
        "facing=north": {"model": "demo:block/cabinet", "y": 180},
        "facing=east": {"model": "demo:block/cabinet", "y": 270},
        "facing=south": {"model": "demo:block/cabinet"},
        "facing=west": {"model": "demo:block/cabinet", "y": 90},
    }

    # Multi-slot subpixel_uv aggregates into one model-level info item sorted after warnings.
    sub_elements = [
        ModelElementSpec.model_validate({
            "from": [0.1, 0, 0], "to": [4.35, 10, 4], "texture": "north",
            "faces": {"south": {"uv": [0, 0, 16, 16]}},
        }),
        ModelElementSpec.model_validate({
            "from": [5.15, 0, 0], "to": [10.4, 8, 4], "texture": "south",
        }),
    ]
    sub_review = run(review_minecraft_model(
        elements=sub_elements,
        textures={"north": bindings["north"], "south": bindings["south"]},
        uv_mode="auto_size",
    )).data
    subpixel_items = [item for item in sub_review.diagnostics if item.code == "subpixel_uv"]
    assert len(subpixel_items) == 1
    assert subpixel_items[0].level == "info" and subpixel_items[0].slot == "model"
    assert "north, south" in subpixel_items[0].message
    levels = [item.level for item in sub_review.diagnostics]
    assert levels == sorted(levels, key=lambda level: 0 if level == "warning" else 1)
