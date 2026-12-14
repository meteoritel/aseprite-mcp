"""Publish standard Lua edits only after a complete native project save."""

import os
import shutil
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import struct
import tempfile

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from collections.abc import Iterable, Mapping
from .colors import parse_hex_color
from .contracts import ContractModel, LayerGroupSpec, LayerPath, NextStep, ToolOutput
from .operations import invoke_operation
from .results import EditReceipt
from .state import get_configured_workspace_dir, prepare_filename
from .workflow import build_next_steps

NATIVE_EXTENSIONS = {".ase", ".aseprite"}
ASEPRITE_MAGIC = 0xA5E0


@dataclass
class EditExecution:
    stdout: str
    layer_paths: list[list[str]]
    committed: bool
    review_error: ToolError | None = None


class _NativeEdit(ContractModel):
    changed: bool
    layer_paths: list[LayerPath]


class _NativeEditWithData[T](_NativeEdit):
    data: T


def edit_output(
    summary: str,
    filename: str,
    execution: EditExecution | None = None,
    frame: int | None = None,
    *,
    tool_name: str | None = None,
    next_steps: list[NextStep] | None = None,
) -> ToolOutput[EditReceipt]:
    receipt = EditReceipt(
        filename=filename,
        layer_paths=execution.layer_paths if execution else [],
        frame=frame,
    )
    resolved_next = next_steps if next_steps is not None else build_next_steps(tool_name, data=receipt)
    return ToolOutput(summary=summary, data=receipt, next=resolved_next)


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


def compile_canvas_layers(
    layer_names: list[str] | None,
    layer_groups: list[LayerGroupSpec] | None,
) -> dict[str, object]:
    if layer_names is not None:
        if not layer_names or any(not name.strip() for name in layer_names):
            raise ToolError("Provide at least one non-blank layer name")
        if len(set(layer_names)) != len(layer_names):
            raise ToolError("Layer names must be unique")
    names = layer_names or []
    return {
        "initial_layers": names,
        "layer_groups": _normalize_layer_groups(layer_groups, set(names), "at top level") if layer_groups is not None else None,
    }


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


async def _execute_edit_operation[T: _NativeEdit](
    operation: str,
    arguments: Mapping[str, object],
    result_type: type[T],
    filename: str | None,
    output_filename: str | None,
    review: Mapping[str, object] | None = None,
) -> tuple[EditExecution, T]:
    destination = Path(native_project_path(output_filename or filename))
    with _stage_native_project(destination) as staged:
        return await _apply_operation(operation, arguments, result_type, filename, staged, destination, review)


async def _apply_operation[T: _NativeEdit](
    operation: str,
    arguments: Mapping[str, object],
    result_type: type[T],
    filename: str | None,
    staged: Path,
    destination: Path,
    review: Mapping[str, object] | None,
) -> tuple[EditExecution, T]:
    outcome = await invoke_operation(
        operation, arguments, result_type, filename=filename, project_output=staged, review=review,
    )
    edit = outcome.value
    if edit.changed:
        _publish_native_project(staged, destination)
    return EditExecution(outcome.stdout, edit.layer_paths, edit.changed, outcome.review_error), edit


async def execute_edit_operation(
    operation: str,
    arguments: Mapping[str, object],
    filename: str | None = None,
    *,
    output_filename: str | None = None,
    review: Mapping[str, object] | None = None,
) -> EditExecution:
    execution, _ = await _execute_edit_operation(operation, arguments, _NativeEdit, filename, output_filename, review)
    return execution


async def execute_edit_with_data[T](
    operation: str,
    arguments: Mapping[str, object],
    result_type: type[T],
    *,
    filename: str | None = None,
    output_filename: str | None = None,
    review: Mapping[str, object] | None = None,
) -> tuple[EditExecution, T]:
    execution, edit = await _execute_edit_operation(
        operation, arguments, _NativeEditWithData[result_type], filename, output_filename, review,
    )
    return execution, edit.data


async def execute_managed_script(
    script: str, filename: str, *, review: Mapping[str, object] | None = None,
) -> EditExecution:
    """Run a user chunk on a working copy and publish the sprite opened for it."""
    destination = Path(native_project_path(filename))
    with _stage_native_project(destination) as staged:
        working_copy = staged.parent / "input" / staged.name
        working_copy.parent.mkdir()
        shutil.copyfile(destination, working_copy)
        source = staged.parent / "user-script.lua"
        source.write_text(script, encoding="utf-8", newline="\n")
        execution, _ = await _apply_operation(
            "run_managed_script", {"script": str(source)}, _NativeEdit, str(working_copy), staged, destination, review,
        )
        return execution
