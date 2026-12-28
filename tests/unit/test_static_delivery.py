"""Publication stages changed targets only."""

from os.path import normcase

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
import pytest

from aseprite_mcp.core.concurrency import ExpandedPlan, ResourceLockManager, scheduled_resources
from aseprite_mcp.core.static_delivery import Texture, deliver_static
from aseprite_mcp.tools import export
from support import run

pytestmark = pytest.mark.unit


def test_preflight_and_publication_preserve_unchanged_png_bytes(tmp_path):
    unchanged = Texture(tmp_path / "a.png", Image.new("RGBA", (2, 1), (12, 34, 56, 0)))
    changed = Texture(tmp_path / "b.png", Image.new("RGBA", (2, 1), "blue"))
    unchanged.image.save(unchanged.target, compress_level=0)
    unchanged.image.save(changed.target, compress_level=0)
    before = unchanged.target.read_bytes()

    def publish(items, dry=False, overwrite="none"):
        return run(deliver_static(
            str(tmp_path / "src.aseprite"), tmp_path, items, dry_run=dry, overwrite=overwrite, png_encoding="indexed",
        ))

    plan = publish([unchanged, changed], dry=True)
    assert [item.status for item in plan.changes] == ["unchanged", "conflict"]
    with pytest.raises(ToolError, match="Existing pixels differ"):
        publish([unchanged, changed])
    assert publish([unchanged]).files == []
    assert changed.target.read_bytes() == before
    published = publish([unchanged, changed], overwrite="textures")
    assert published.files == [str(changed.target)]
    assert unchanged.target.read_bytes() == before
    with Image.open(changed.target) as decoded:
        assert decoded.mode == "P"
        assert decoded.convert("RGBA").tobytes() == changed.image.tobytes()


def test_indexed_reexport_preserves_the_published_file(tmp_path):
    image = Image.new("RGBA", (2, 1), (12, 34, 56, 0))
    image.putpixel((1, 0), (12, 34, 56, 1))
    texture = Texture(tmp_path / "cutout.png", image)

    def publish(dry_run):
        return run(deliver_static(
            str(tmp_path / "source.png"), tmp_path, [texture], dry_run=dry_run,
            overwrite="textures", png_encoding="indexed",
        ))

    publish(False)
    before = texture.target.read_bytes()
    image.putpixel((0, 0), (90, 80, 70, 0))
    assert publish(True).changes[0].status == "unchanged"
    assert publish(False).files == []
    image.putpixel((1, 0), (13, 34, 56, 1))
    assert publish(True).changes[0].status == "modified"
    assert texture.target.read_bytes() == before


@pytest.mark.parametrize("dry_run", [True, False])
def test_unchanged_png_still_requires_indexed_capacity(tmp_path, dry_run):
    image = Image.new("RGBA", (257, 1))
    image.putdata([(x % 256, x // 256, 0, 255) for x in range(257)])
    texture = Texture(tmp_path / "many.png", image)
    image.save(texture.target)
    before = texture.target.read_bytes()
    with pytest.raises(ToolError, match="256-entry"):
        run(deliver_static(
            str(tmp_path / "source.png"), tmp_path, [texture], dry_run=dry_run,
            overwrite="textures", png_encoding="indexed",
        ))
    assert texture.target.read_bytes() == before


@pytest.mark.parametrize("kind", ["block", "model", "plant", "frame"])
def test_known_output_contention_precedes_native_sampling(tmp_path, kind):
    source = tmp_path / "untouched.aseprite"
    source.touch()
    root = tmp_path / "out"
    texture = root / "assets/example/textures/block/mint.png"
    args = dict(filename=str(source), output_directory=str(root))
    if kind == "frame":
        texture = root / "mint_1.png"
        delivery = export.export_static_textures(**args, frame_index=1, filename_pattern="mint_{frame_index}.png")
    elif kind == "block":
        delivery = export.export_minecraft_block(**args, template="cube_all", block_id="example:mint")
    elif kind == "model":
        delivery = export.export_minecraft_model(**args, preset="slab", block_id="example:mint")
    else:
        delivery = export.export_minecraft_plant(**args, frame_index=1, model_template="cross", block_id="example:mint")

    async def prepare():
        manager = ResourceLockManager()
        key = normcase(str(texture))
        async with manager.acquire([(key, True)]), scheduled_resources(manager, [(normcase(str(source)), False)]):
            with pytest.raises(ExpandedPlan) as expanded:
                await delivery
            assert (key, True) in expanded.value.plan
            assert (key + ".mcmeta", False) in expanded.value.plan

    run(prepare())
