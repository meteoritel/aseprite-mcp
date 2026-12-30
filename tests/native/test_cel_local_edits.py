"""Check stored cels, not just visible composites, after native edits."""

import json
from pathlib import Path
from struct import pack, pack_into, unpack_from

from PIL import Image
import pytest

from aseprite_mcp.core.commands import AsepriteCommand
from aseprite_mcp.core.editing import execute_edit_operation
from aseprite_mcp.core.geometry import PathOperation
from aseprite_mcp.core.state import get_active_file, set_active_file
from aseprite_mcp.tools import drawing, export, fx, selection, sprite_map
from support import digest, failure, map_edits, run

pytestmark = pytest.mark.native

RED = "ff0000ff"
GREEN = "00ff00ff"
BLUE = "0000ffff"
COLORS = {"R": "#" + RED, "G": "#" + GREEN, "B": "#" + BLUE}
ORIGINAL = {
    (-2, -1): BLUE, (-1, 1): RED, (0, 1): RED, (1, 1): GREEN, (2, 1): BLUE,
    (4, 2): "ab127500", (4, 3): RED,
}
BOUNDS = [-2, -1, 7, 5]


def _chunk(kind, payload):
    return pack("<IH", 6 + len(payload), kind) + payload


def _frame(chunks):
    content = b"".join(chunks)
    return pack("<IHHH2xI", 16 + len(content), 0xF1FA, len(chunks), 90, len(chunks)) + content


def _cel(layer, bounds, pixels, *, linked=False):
    x, y, width, height = bounds
    header = pack("<HhhBHh5x", layer, x, y, 255, int(linked), 0)
    if linked:
        return _chunk(0x2005, header + pack("<H", 0))
    raw = bytearray(width * height * 4)
    for (px, py), color in pixels.items():
        offset = ((py - y) * width + px - x) * 4
        raw[offset:offset + 4] = bytes.fromhex(color)
    return _chunk(0x2005, header + pack("<HH", width, height) + raw)


def _palette(colors):
    header = pack("<III8x", len(colors), 0, len(colors) - 1)
    return _chunk(0x2019, header + b"".join(pack("<H", 0) + bytes.fromhex(color) for color in colors))


def _palette_lengths(path):
    # Reopening alone cannot distinguish a single sized palette from duplicate chunks.
    raw = path.read_bytes()
    offset = 128
    lengths = []
    frame_count, = unpack_from("<H", raw, 6)
    for frame in range(1, frame_count + 1):
        size, count, extended = unpack_from("<I2xH4xI", raw, offset)
        end = offset + size
        offset += 16
        for _ in range(extended or count):
            length, kind = unpack_from("<IH", raw, offset)
            if kind == 0x2019:
                colors, = unpack_from("<I", raw, offset + 6)
                lengths.append((frame, colors))
            offset += length
        assert offset == end
    assert offset == len(raw)
    return lengths


@pytest.fixture
def project(tmp_path):
    # Raw and linked ASE chunks keep the oracle independent of Aseprite tool selection and trimming.
    layers = [
        _chunk(0x2004, pack("<6HB3xH", 1, 0, 0, 0, 0, 0, 255, len(name)) + name)
        for name in (b"ink", b"rest", b"copy", b"far")
    ]
    window = pack("<IIIH", 1, 0, 0, 4) + b"tile" + pack("<IiiII", 0, 1, 1, 4, 3)
    first = _frame([
        *layers, _palette([RED, GREEN, BLUE]), _chunk(0x2022, window),
        _cel(0, BOUNDS, ORIGINAL), _cel(1, BOUNDS, ORIGINAL),
        _cel(3, [-3000, -2600, 1, 1], {(-3000, -2600): GREEN}),
    ])
    links = [_cel(index, BOUNDS, {}, linked=True) for index in (0, 1)]
    frames = first + _frame(links) + _frame([_palette([BLUE, RED]), *links])
    header = bytearray(128)
    pack_into("<I5HIH", header, 0, len(header) + len(frames), 0xA5E0, 3, 13, 9, 32, 1, 90)
    pack_into("<HBB", header, 32, 3, 1, 1)
    path = tmp_path / "linked.aseprite"
    path.write_bytes(header + frames)
    return path


READ_CELS = """
local sprite = app.activeSprite
local result = {layers={}, cels={}, palettes={}}
local pc = app.pixelColor
local function hex(p)
    return string.format("%02x%02x%02x%02x", pc.rgbaR(p), pc.rgbaG(p), pc.rgbaB(p), pc.rgbaA(p))
end
for _, layer in ipairs(sprite.layers) do
    table.insert(result.layers, layer.name)
    for _, cel in ipairs(layer.cels) do
        local pos, img = cel.position, cel.image
        local pixels = {}
        for it in img:pixels() do
            if it() ~= 0 then
                table.insert(pixels, {it.x + pos.x, it.y + pos.y, hex(it())})
            end
        end
        result.cels[layer.name .. cel.frameNumber] = {
            id=img.id, bounds={pos.x, pos.y, img.width, img.height}, pixels=pixels,
        }
    end
end
for index = 1, #sprite.palettes do
    local pal = sprite.palettes[index]
    local colors = {}
    for i = 0, #pal - 1 do table.insert(colors, hex(pal:getColor(i).rgbaPixel)) end
    table.insert(result.palettes, {pal.frameNumber, colors})
end
local out = assert(io.open(app.params.report, "wb"))
out:write(json.encode(result))
out:close()
"""


def _reopen(path):
    script = path.with_suffix(".lua")
    report = path.with_suffix(".json")
    script.write_text(READ_CELS, encoding="utf-8")
    run(AsepriteCommand.run_command([
        "--batch", str(path), "--script-param", f"report={report}", "--script", str(script),
    ]))
    data = json.loads(report.read_bytes())
    assert data["palettes"][1:] == [[3, [BLUE, RED]]]
    for cel in data["cels"].values():
        cel["pixels"] = {(x, y): color for x, y, color in cel["pixels"]}
    return data


def _assert_cel(cels, key, pixels, bounds=BOUNDS):
    assert cels[key]["bounds"] == bounds
    assert cels[key]["pixels"] == pixels


def _maps(path, *patches, palette=COLORS, sync=False):
    return sprite_map.draw_sprite_maps(
        filename=str(path), frame_index=1, maps=map_edits(patches), palette=palette, sync_palette=sync,
    )


def _patch(name, x, y, row, **fields):
    return dict(layer_name=name, x=x, y=y, rows=[row], **fields)


def test_linked_targets_plan_once_from_final_deltas(project, monkeypatch):
    metrics = project.with_suffix(".metrics.json")
    wrapper = project.with_suffix(".metrics.lua")
    wrapper.write_text("""
        CEL_EDIT_METRICS = {}
        dofile(app.fs.joinPath(app.params.runtime, "run.lua"))
        local out = assert(io.open(app.params.metrics, "wb"))
        out:write(json.encode(CEL_EDIT_METRICS))
        out:close()
    """, encoding="utf-8")
    execute = AsepriteCommand.run_command

    async def measure(args):
        assert Path(args[-1]).name == "run.lua"
        return await execute([*args[:-2], "--script-param", f"metrics={metrics}", "--script", str(wrapper)])

    with monkeypatch.context() as scoped:
        scoped.setattr(AsepriteCommand, "run_command", staticmethod(measure))
        receipt = run(_maps(
            project,
            _patch("ink", -3, 0, "RRRGBRGR", frame_index=2, slice_name="tile"),
            _patch("rest", 12, 8, "R"),
            _patch(["ink"], 3, 1, "..", frame_index=2, erase_transparent=True),
            _patch("ink", 6, 4, "R", frame_index=2),
            _patch("rest", 12, 8, ".", erase_transparent=True),
            _patch("ink", 5, 4, "BR", frame_index=2),
        )).data
    assert receipt.write_status == "committed" and receipt.layer_paths == [["ink"], ["rest"]]
    first = receipt.patches[0]
    assert (first.outside_canvas, first.outside_slice) == (2, 2)
    assert first.changed_bounds == {"x": 3, "y": 1, "width": 2, "height": 1}
    assert [(p.changed_pixels, p.identical_pixels) for p in receipt.patches] == [
        (2, 2), (1, 0), (2, 0), (1, 0), (1, 0), (1, 1),
    ]
    assert not any(p.structural_changes for p in receipt.patches)
    assert json.loads(metrics.read_bytes()) == {
        '["ink"]:2': {"allocations": 1, "allocated_area": 9 * 6},
        '["rest"]:1': {"allocations": 0, "allocated_area": 0},
    }
    cels = _reopen(project)["cels"]
    _assert_cel(cels, "ink2", ORIGINAL | {(5, 4): BLUE, (6, 4): RED}, [-2, -1, 9, 6])
    for key in ("ink1", "ink3", "rest1", "rest2", "rest3"):
        _assert_cel(cels, key, ORIGINAL)
    assert cels["ink1"]["id"] == cels["ink3"]["id"] != cels["ink2"]["id"]
    assert len({cels[f"rest{f}"]["id"] for f in (1, 2, 3)}) == 1


def test_palette_scope_changes_without_pixel_writes(project):
    before = digest(project)
    edits = (_patch("ink", 11, 7, "G"), _patch("ink", 11, 7, ".", erase_transparent=True))
    same = run(_maps(project, *edits, sync=True)).data
    assert same.write_status == "unchanged" and not same.palette_changed and not same.layer_paths
    assert digest(project) == before and get_active_file() == str(project)
    colors = {"G": "#00ff0080", "B": "#0000ff", "R": "#ff0000"}
    changed = run(_maps(project, *edits, palette=colors, sync=True)).data
    assert changed.write_status == "committed" and changed.palette_changed
    assert changed.layer_paths == [["ink"]]
    assert _palette_lengths(project) == [(1, 3), (3, 2)]
    stored = _reopen(project)
    assert stored["palettes"] == [[1, ["00ff0080", BLUE, RED]], [3, [BLUE, RED]]]
    assert len({stored["cels"][f"ink{f}"]["id"] for f in (1, 2, 3)}) == 1
    only = run(_maps(project, _patch("ink", 0, 0, "."), sync=True)).data
    assert only.write_status == "committed" and only.palette_changed and not only.layer_paths
    assert _palette_lengths(project) in ([(3, 2)], [(1, 3), (3, 2)])
    assert _reopen(project)["palettes"] == [[1, [RED, GREEN, BLUE]], [3, [BLUE, RED]]]


@pytest.mark.parametrize("x, row", [(13, "R"), (1, ".")])
def test_ineffective_write_does_not_authorize_missing_layer(project, x, row):
    before = digest(project)
    set_active_file(str(project.with_name("other.ase")))
    error = failure(_maps(
        project, _patch("future", x, 2, row, erase_transparent=True),
        _patch("future", 2, 2, "G", create_if_missing=False),
    ))
    assert "maps[1]" in error and "not found" in error
    assert digest(project) == before and get_active_file() != str(project)


def test_first_effective_write_sets_layer_order_and_cel_existence(project):
    result = run(_maps(
        project, _patch("last", -1, 0, "G"), _patch("first", 2, 0, "B"),
        _patch(["last"], 8, 2, "R"), _patch("last", 8, 2, ".", erase_transparent=True, create_if_missing=False),
    )).data
    assert result.layer_paths == [["first"], ["last"]]
    assert [p.structural_changes for p in result.patches] == [
        [], ["created_layer", "created_cel"], ["created_layer", "created_cel"], [],
    ]
    reopened = _reopen(project)
    assert reopened["layers"][-2:] == ["first", "last"]
    _assert_cel(reopened["cels"], "first1", {(2, 0): BLUE}, [2, 0, 1, 1])
    _assert_cel(reopened["cels"], "last1", {}, [0, 0, 1, 1])


def test_cel_budget_refuses_whole_group_only_for_surviving_extension(project):
    before = digest(project)
    error = failure(_maps(project, _patch("ok", 0, 0, "B"), _patch("far", 2, 3, "R")))
    assert "Cel expansion exceeds" in error and digest(project) == before
    result = run(_maps(
        project, _patch("far", 2, 3, "R"), _patch("far", 2, 3, ".", erase_transparent=True),
        _patch("ok", 0, 0, "B"),
    )).data
    assert result.write_status == "committed"
    _assert_cel(_reopen(project)["cels"], "far1", {(-3000, -2600): GREEN}, [-3000, -2600, 1, 1])


def test_snapshot_overlap_clipped_alpha_and_reverse_write(project):
    args = dict(filename=str(project), layer_name="ink", frame_index=1)
    copy = run(selection.copy_region(
        **args, x=0, y=1, width=3, height=1, dest_x=10, dest_y=8, target_layer_name="copy",
    ))
    assert copy.data.layer_paths == [["copy"]]
    copied = _reopen(project)["cels"]
    assert len({copied[f"ink{f}"]["id"] for f in (1, 2, 3)}) == 1
    _assert_cel(copied, "ink1", ORIGINAL)
    _assert_cel(copied, "copy1", {(10, 8): RED, (11, 8): GREEN, (12, 8): BLUE}, [10, 8, 3, 1])

    run(selection.move_region(**args, x=0, y=1, width=3, height=1, dest_x=1, dest_y=1))
    moved = ORIGINAL | {(1, 1): RED, (2, 1): GREEN, (3, 1): BLUE}
    del moved[0, 1]
    _assert_cel(_reopen(project)["cels"], "ink1", moved)

    path = project.with_name("wash.png")
    wash = Image.new("RGBA", (5, 1))
    wash.putpixel((0, 0), (255, 255, 0, 255))
    wash.putpixel((4, 0), (255, 0, 0, 128))
    wash.save(path)
    receipt = run(export.import_image_as_layer(**args, image_path=str(path), x=-1, y=1)).data
    assert receipt.write_status == "committed" and receipt.outcome == "imported" and receipt.clipped
    assert receipt.source.visible_pixels == receipt.prepared.visible_pixels == 2
    assert receipt.overlap.model_dump() == {
        "region": {"x": 0, "y": 1, "width": 4, "height": 1}, "source_visible": 1,
        "target_visible_before": 3, "target_visible_after": 3,
    }
    _assert_cel(_reopen(project)["cels"], "ink1", moved | {(3, 1): "80007fff"})
    run(_maps(project, _patch("ink", 3, 1, "B")))
    cels = _reopen(project)["cels"]
    _assert_cel(cels, "ink1", moved)
    for key in ("ink2", "ink3"):
        _assert_cel(cels, key, ORIGINAL)
    assert cels["ink2"]["id"] == cels["ink3"]["id"] != cels["ink1"]["id"]


def test_active_tool_geometry_dither_and_blended_stamps(project):
    args = dict(filename=str(project), layer_name="ink", frame_index=2)
    run(drawing.draw_rectangle_at(**args, x=5, y=4, width=2, height=2, color="#00ff00", fill=True))
    expected = ORIGINAL | {(x, y): GREEN for x in (5, 6) for y in (4, 5)}
    _assert_cel(_reopen(project)["cels"], "ink2", expected, [-2, -1, 9, 7])
    line = PathOperation(kind="path", layer_name="ink", color="#0000ff",
                         points=[{"x": -1, "y": 2}, {"x": 4, "y": 2}])
    result = run(drawing.draw_geometry(filename=str(project), frame_index=2, slice_name="tile", operations=[line]))
    assert result.data.outside_slice == 2
    expected.update({(x, 3): BLUE for x in range(1, 5)})
    run(fx.apply_dither_pattern(
        **args, x=-1, y=0, width=3, height=1, color_a="#ff0000", color_b="#00ff00", density=0.5,
    ))
    expected.update({(0, 0): GREEN, (1, 0): RED})
    stamp = project.with_name("stamp.png")
    Image.new("RGBA", (1, 1), (255, 0, 0, 128)).save(stamp)
    for index, operation in enumerate(("stamp_ui_patch", "stamp_text"), start=1):
        run(execute_edit_operation(operation, {
            "layer_name": "ink", "frame_index": 2, "image": str(stamp), "x": index, "y": 3,
            "create_if_missing": False,
        }, str(project)))
        expected[index, 3] = "80007fff"
    cels = _reopen(project)["cels"]
    _assert_cel(cels, "ink2", expected, [-2, -1, 9, 7])
    _assert_cel(cels, "ink1", ORIGINAL)
    assert cels["ink1"]["id"] == cels["ink3"]["id"] != cels["ink2"]["id"]


def test_slice_outline_and_shadow_only_replace_the_local_destination(project):
    args = dict(filename=str(project), frame_index=2, slice_name="tile")
    shadow = run(fx.drop_shadow(**args, layer_name="ink", shadow_layer="rest", dx=1, dy=0))
    assert shadow.data.layer_paths == [["rest"]] and shadow.data.outside_slice == 1
    expected = ORIGINAL.copy()
    for point in ((1, 1), (2, 1), (4, 3)):
        del expected[point]
    expected.update({(2, 1): "00000080", (3, 1): "00000080"})
    run(fx.outline_cel(**args, layer_name="rest", color="#00ff00"))
    expected.update({point: GREEN for point in ((1, 1), (4, 1), (2, 2), (3, 2))})
    cels = _reopen(project)["cels"]
    _assert_cel(cels, "rest2", expected)
    _assert_cel(cels, "rest1", ORIGINAL)
    _assert_cel(cels, "ink2", ORIGINAL)
    assert cels["rest1"]["id"] == cels["rest3"]["id"] != cels["rest2"]["id"]
