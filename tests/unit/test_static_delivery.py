"""Publication stages changed targets only."""

from os.path import normcase
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
import pytest

from aseprite_mcp.core.concurrency import ExpandedPlan, ResourceLockManager, scheduled_resources
from aseprite_mcp.core.static_delivery import Texture, deliver_static
from aseprite_mcp.tools import export
from support import run

pytestmark = pytest.mark.unit


def test_dry_conflicting_and_unchanged_targets_skip_encoding(tmp_path, monkeypatch):
    unchanged = Texture(tmp_path / "a.png", Image.new("RGBA", (1, 1), "red"))
    changed = Texture(tmp_path / "b.png", Image.new("RGBA", (1, 1), "blue"))
    unchanged.image.save(unchanged.target)
    unchanged.image.save(changed.target)
    encoded = []
    save = Image.Image.save

    def record_save(image, target, **options):
        encoded.append(image)
        save(image, target, **options)

    monkeypatch.setattr(Image.Image, "save", record_save)

    def publish(items, dry=False, overwrite="none"):
        return run(deliver_static(str(tmp_path / "src.aseprite"), tmp_path, items,
                                  dry_run=dry, overwrite=overwrite))

    plan = publish([unchanged, changed], dry=True)
    assert [item.status for item in plan.changes] == ["unchanged", "conflict"]
    with pytest.raises(ToolError, match="Existing pixels differ"):
        publish([unchanged, changed])
    assert publish([unchanged]).files == []
    assert not encoded
    files = publish([unchanged, changed], overwrite="textures").files
    assert list(map(Path, files)) == [changed.target]
    assert encoded == [changed.image]


def test_indexed_reexport_ignores_hidden_rgb_but_tracks_partial_alpha(tmp_path):
    image = Image.new("RGBA", (2, 1), (12, 34, 56, 0))
    image.putpixel((1, 0), (12, 34, 56, 1))
    texture = Texture(tmp_path / "cutout.png", image)

    def publish(dry_run):
        return run(deliver_static(
            str(tmp_path / "source.png"), tmp_path, [texture], dry_run=dry_run,
            overwrite="textures", png_encoding="indexed",
        ))

    publish(False)
    assert publish(True).changes[0].status == "unchanged"
    assert image.getpixel((0, 0)) == (12, 34, 56, 0)
    image.putpixel((1, 0), (13, 34, 56, 1))
    assert publish(True).changes[0].status == "modified"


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
