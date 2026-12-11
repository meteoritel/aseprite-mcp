"""Publish standard Lua edits only after a complete native project save."""

import json
import os
import shutil
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import struct
import tempfile

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from collections.abc import Iterable
from .colors import parse_hex_color
from .commands import AsepriteCommand, lua_escape
from .contracts import LayerGroupSpec, NextStep, ToolOutput
from .results import EditReceipt
from .state import get_configured_workspace_dir, prepare_filename
from .workflow import build_next_steps

NATIVE_EXTENSIONS = {".ase", ".aseprite"}
ASEPRITE_MAGIC = 0xA5E0
UNCHANGED_MARKER = "PROJECT_UNCHANGED"


@dataclass
class EditExecution:
    stdout: str
    layer_paths: list[list[str]]
    committed: bool


def edit_output(
    summary: str,
    filename: str,
    execution: EditExecution | None = None,
    frame: int | None = None,
    *,
    tool_name: str = "edit",
    next_steps: list[NextStep] | None = None,
) -> ToolOutput[EditReceipt]:
    receipt = EditReceipt(
        filename=filename,
        layer_paths=execution.layer_paths if execution else [],
        frame=frame,
    )
    resolved_next = next_steps if next_steps is not None else build_next_steps(tool_name, data=receipt)
    return ToolOutput(summary=summary, data=receipt, next=resolved_next)


def _edit_execution(output: str) -> EditExecution:
    paths, lines = [], []
    committed = True
    for line in output.splitlines():
        if line.startswith("EDIT_TARGETS:"):
            paths.extend(json.loads(line.removeprefix("EDIT_TARGETS:")))
        elif line == UNCHANGED_MARKER:
            committed = False
        else:
            lines.append(line)
    return EditExecution("\n".join(lines), paths, committed)


def native_project_path(filename: str) -> str:
    path = Path(filename)
    if not path.suffix:
        return str(path.with_suffix(".aseprite"))
    if path.suffix.lower() not in NATIVE_EXTENSIONS:
        raise ToolError("Use .aseprite or .ase for an editable project; use export tools for images")
    return str(path)


def new_project_path(filename: str) -> str:
    if not filename:
        raise ToolError("Specify a project filename, e.g. 'D:/art/sprites/coin.aseprite'")
    if not os.path.isabs(filename) and get_configured_workspace_dir() is None:
        raise ToolError(
            "Specify an ABSOLUTE project filename (or configure ASEPRITE_MCP_WORKSPACE), "
            f"e.g. 'D:/art/sprites/coin.aseprite'. Got: {filename!r}"
        )
    return native_project_path(prepare_filename(filename, must_exist=False, anchor=False))


def parse_palette_colors(colors: Iterable[str]) -> list[tuple[int, int, int, int]]:
    """Parse hex colors into RGBA tuples for Aseprite palettes."""
    parsed: list[tuple[int, int, int, int]] = []
    for color in colors:
        rgba = parse_hex_color(color)
        if rgba is None:
            raise ToolError(f"Invalid color {color!r}: expected #RGB, #RGBA, #RRGGBB or #RRGGBBAA")
        parsed.append(rgba)
    return parsed


def set_palette_lua(rgba_colors: list[tuple[int, int, int, int]], sprite_var: str = "spr") -> str:
    """Build Lua statements that set the sprite's palette in slot order."""
    if not rgba_colors:
        return ""
    entries = "\n".join(
        f"    _pal:setColor({index}, Color{{r={r}, g={g}, b={b}, a={a}}})"
        for index, (r, g, b, a) in enumerate(rgba_colors)
    )
    return f"""
    local _pal = Palette({len(rgba_colors)})
{entries}
    {sprite_var}:setPalette(_pal)
"""


def _normalize_layer_groups(
    groups: list[LayerGroupSpec | dict],
    sibling_names: set[str],
    context: str,
) -> list[dict]:
    normalized: list[dict] = []
    for raw_group in groups:
        if isinstance(raw_group, LayerGroupSpec):
            group = raw_group
        else:
            try:
                group = LayerGroupSpec.model_validate(raw_group)
            except ValidationError as exc:
                raise ToolError(f"Invalid layer group specification {context}: {exc}") from exc
        name = group.name
        if not name.strip():
            raise ToolError("Provide non-blank group names")
        if name in sibling_names:
            raise ToolError(f"Duplicate layer or group name {name!r} {context}")
        sibling_names.add(name)
        if not group.layers and not group.groups:
            raise ToolError(f"Layer group {name!r} must define at least one child layer or subgroup")
        children: list[str | dict] = []
        child_names: set[str] = set()
        for layer_name in group.layers:
            if not layer_name.strip():
                raise ToolError(f"Provide non-blank layer names inside group {name!r}")
            if layer_name in child_names:
                raise ToolError(f"Duplicate layer or group name {layer_name!r} inside group {name!r}")
            child_names.add(layer_name)
            children.append(layer_name)
        if group.groups:
            children.extend(_normalize_layer_groups(group.groups, child_names, f"inside group {name!r}"))
        normalized.append({"name": name, "layers": children})
    return normalized


def new_canvas_lua(
    width: int,
    height: int,
    layer_names: list[str] | None = None,
    layer_groups: list[LayerGroupSpec] | None = None,
) -> str:
    script = f"local spr = Sprite({width}, {height})\n"
    if layer_names is not None:
        if not layer_names or any(not name.strip() for name in layer_names):
            raise ToolError("Provide at least one non-blank layer name")
        if len(set(layer_names)) != len(layer_names):
            raise ToolError("Layer names must be unique")

    if layer_groups is None:
        if layer_names is None:
            return script
        names = lua_escape(json.dumps(layer_names, ensure_ascii=False))
        return script + f'''
    local initial_layers = json.decode("{names}")
    spr.layers[1].name = initial_layers[1]
    for index = 2, #initial_layers do
        spr:newLayer().name = initial_layers[index]
    end
    '''

    top_names = set(layer_names or ())
    compiled_groups = _normalize_layer_groups(layer_groups, top_names, "at top level")
    flat_names = lua_escape(json.dumps(layer_names or [], ensure_ascii=False))
    groups_json = lua_escape(json.dumps(compiled_groups, ensure_ascii=False))
    return script + f'''
    local _initial_default = spr.layers[1]
    local initial_layers = json.decode("{flat_names}")
    local layer_groups = json.decode("{groups_json}")
    for _, layer_name in ipairs(initial_layers) do
        spr:newLayer().name = layer_name
    end
    local function build_group(spec, parent)
        local grp = spr:newGroup()
        grp.name = spec.name
        if parent then grp.parent = parent end
        for _, item in ipairs(spec.layers) do
            if type(item) == "string" then
                local lyr = spr:newLayer()
                lyr.name = item
                lyr.parent = grp
            else
                build_group(item, grp)
            end
        end
    end
    for _, group_spec in ipairs(layer_groups) do
        build_group(group_spec, nil)
    end
    spr:deleteLayer(_initial_default)
    '''


def validate_native_project(filename: str | Path) -> None:
    with open(filename, "rb") as project:
        header = project.read(6)
    if len(header) != 6:
        raise ToolError("Aseprite did not save a complete native project")
    size, magic = struct.unpack("<IH", header)
    if magic != ASEPRITE_MAGIC or size != os.path.getsize(filename):
        raise ToolError("Aseprite saved an invalid native project")


@contextmanager
def _stage_native_project(destination: Path):
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".aseprite-edit-", dir=destination.parent) as staging:
            yield Path(staging) / destination.name
    except OSError as exc:
        raise ToolError(f"Could not save project '{destination}': {exc}") from exc


def _publish_native_project(staged: Path, destination: Path) -> None:
    if not staged.is_file():
        raise ToolError("Aseprite exited successfully but saved no project")
    validate_native_project(staged)
    os.replace(staged, destination)


async def execute_edit_script(script: str, filename: str | None = None, *, output_filename: str | None = None) -> EditExecution:
    """Run Lua using save_project(sprite), then replace its exact native target.

    filename opens an existing source. output_filename selects a separate
    destination or supplies the destination when creating a new project.
    """
    destination = Path(native_project_path(output_filename or filename))
    with _stage_native_project(destination) as staged:
        prelude = f'''_aseprite_edit_targets = {{}}
        local function save_project(sprite)
            sprite:saveAs("{lua_escape(staged.as_posix())}")
            print("EDIT_TARGETS:" .. json.encode(_aseprite_edit_targets))
        end
        '''
        output = await AsepriteCommand.execute_lua_script_checked(prelude + script, filename)
        execution = _edit_execution(output)
        if execution.committed:
            _publish_native_project(staged, destination)
        return execution


async def execute_managed_script(script: str, filename: str) -> str:
    """Run a user chunk on a working copy and publish the sprite opened for it."""
    destination = Path(native_project_path(filename))
    with _stage_native_project(destination) as staged:
        working_copy = staged.parent / "input" / staged.name
        working_copy.parent.mkdir()
        shutil.copyfile(destination, working_copy)
        wrapped = f'''
        local target = app.activeSprite
        if not target then error("Could not open the target sprite") end
        local run = assert(load("{lua_escape(script)}", "@user-script", "t"))
        run()
        target:saveAs("{lua_escape(staged.as_posix())}")
        '''
        output = await AsepriteCommand.execute_lua_script(wrapped, str(working_copy))
        _publish_native_project(staged, destination)
        return output
