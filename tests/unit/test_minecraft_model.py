"""Java cuboids, UV orientation, Alpha compositing and publication rules."""

import json
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
import pytest

from aseprite_mcp.core.minecraft.custom_block import ElementRotation, ModelElementSpec, TextureSlotBinding, plan_model
from aseprite_mcp.core.minecraft.geometry import Rotation, automatic_uv, build_element_quads
from aseprite_mcp.core.minecraft.render import OrthoCamera, render_quad_scene, texture_bytes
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
