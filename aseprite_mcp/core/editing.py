"""Publish standard Lua edits only after a complete native project save."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import struct
import tempfile
from typing import TYPE_CHECKING

from mcp.server.mcpserver.exceptions import ToolError

from .colors import hex_rgba
from .commands import AsepriteProcessError
from .contracts import ContractModel, LayerGroupSpec, LayerPath, NextStep, ToolOutput
from .file_publication import (
    FileCondition, FileReplacement, check_paths, existing_target, publish_files, read_file, verify_target,
)
from .operations import LuaBatch, LuaBatchRunner, read_result
from .pixel_sample import ReviewSample, SampleBudgetResult
from .results import EditReceipt
from .state import get_configured_workspace_dir, prepare_filename
from .workflow import edit_project_steps, safe_next

if TYPE_CHECKING:
    from .frame_review import EditReviewOutcome, PreparedFrameReview

NATIVE_EXTENSIONS = {".ase", ".aseprite"}
ASEPRITE_MAGIC = 0xA5E0


@dataclass(frozen=True, slots=True)
class EditExecution:
    stdout: str
    layer_paths: list[list[str]]
    committed: bool
    inline_review: EditReviewOutcome | None = None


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
    next_steps: list[NextStep] | None = None,
) -> ToolOutput[EditReceipt]:
    receipt = EditReceipt(
        filename=filename,
        layer_paths=execution.layer_paths if execution else [],
        frame=frame,
    )
    resolved_next = safe_next(edit_project_steps, filename, frame) if next_steps is None else next_steps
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
    return [hex_rgba(color) for color in colors]


def _normalize_layer_groups(
    groups: list[LayerGroupSpec],
    sibling_names: set[str],
    context: str,
) -> list[dict]:
    normalized: list[dict] = []
    for group in groups:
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
        if any(not name.strip() for name in layer_names):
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
        header = project.read(12)
    if len(header) != 12:
        raise ToolError("Aseprite did not save a complete native project")
    size, magic, frames, width, height = struct.unpack("<I4H", header)
    if magic != ASEPRITE_MAGIC or size != os.path.getsize(filename) or not (frames and width and height):
        raise ToolError("Aseprite saved an invalid native project")


@contextmanager
def _batch_directory(operation: str) -> Iterator[Path]:
    try:
        with tempfile.TemporaryDirectory(prefix="aseprite-operation-") as directory:
            yield Path(directory)
    except OSError as exc:
        raise ToolError(f"Could not prepare Aseprite operation {operation}: {exc}") from exc


@contextmanager
def _stage_native_project(destination: Path) -> Iterator[Path]:
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".aseprite-edit-", dir=destination.parent) as staging:
            yield Path(staging) / destination.name
    except OSError as exc:
        raise ToolError(f"Could not save project '{destination}': {exc}") from exc


def _publish_native_project(
    staged: Path, destination: FileCondition, inputs: Sequence[FileCondition],
) -> FileCondition:
    if not staged.is_file():
        raise ToolError("Aseprite saved no project")
    validate_native_project(staged)
    published, = publish_files([FileReplacement(staged, destination)], inputs=inputs)
    return published


class NativeEditRunner:
    """Coordinate staged native edits, project publication, and inline frame review."""

    def __init__(self, run_batch: LuaBatchRunner = LuaBatch.run) -> None:
        self._run_batch = run_batch

    async def _commit_batch[T: _NativeEdit](
        self,
        batch: LuaBatch,
        result_type: type[T],
        staged: Path,
        destination: FileCondition,
        inputs: Sequence[FileCondition],
    ) -> tuple[str, T, FileCondition, ReviewSample | SampleBudgetResult | None, Exception | None]:
        has_review = batch.review is not None
        process_error: AsepriteProcessError | None = None
        try:
            stdout = await self._run_batch(batch)
        except AsepriteProcessError as exc:
            if not has_review or not batch.result_path.is_file():
                raise
            process_error = exc
            stdout = exc.stdout

        with batch.open_results() as results:
            edit = read_result(results, result_type, batch.operation, final=not has_review)
            project = _publish_native_project(staged, destination, inputs) if edit.changed else destination
            if not has_review:
                return stdout, edit, project, None, None

            review_sample: ReviewSample | SampleBudgetResult | None = None
            review_error: Exception | None = process_error
            if review_error is None:
                try:
                    review_sample = read_result(
                        results, ReviewSample | SampleBudgetResult, "sample_frame", final=True,
                    )
                except (ToolError, OSError) as exc:
                    review_error = exc
        return stdout, edit, project, review_sample, review_error

    async def _execute_with_staging[T: _NativeEdit](
        self,
        destination: FileCondition,
        inputs: Sequence[FileCondition],
        operation: str,
        result_type: type[T],
        prepare_batch: Callable[[Path, Path, dict[str, object] | None], LuaBatch],
        review: PreparedFrameReview | None,
    ) -> tuple[EditExecution, T]:
        check_paths(inputs, [destination])
        with _batch_directory(operation) as batch_dir:
            sample_dir: Path | None = None
            review_args: dict[str, object] | None = None
            if review is not None:
                sample_dir = batch_dir / "review"
                sample_dir.mkdir()
                review_args = review.sample_arguments(sample_dir)

            with _stage_native_project(destination.path) as staged:
                batch = prepare_batch(batch_dir, staged, review_args)
                stdout, edit, project, review_sample, review_error = await self._commit_batch(
                    batch, result_type, staged, destination, inputs,
                )

            if review is None:
                return EditExecution(stdout, edit.layer_paths, edit.changed), edit

            assert sample_dir is not None
            inline_review = review.finish_inline_review(
                sample_dir, committed=edit.changed, project=project, sample=review_sample, error=review_error,
            )
            return EditExecution(stdout, edit.layer_paths, edit.changed, inline_review), edit

    async def _execute_edit[T: _NativeEdit](
        self,
        operation: str,
        arguments: Mapping[str, object],
        result_type: type[T],
        filename: str | None,
        destination: FileCondition | None,
        inputs: Sequence[FileCondition],
        review: PreparedFrameReview | None,
    ) -> tuple[EditExecution, T]:
        if destination is None:
            if filename is None:
                raise ToolError(f"Operation {operation} requires a target project filename")
            path = Path(native_project_path(filename))
            if review is None:
                destination = existing_target(path)
            else:
                destination = review.project
                verify_target(destination)
        else:
            native_project_path(str(destination.path))
            verify_target(destination)

        def prepare(batch_dir: Path, staged: Path, review_args: dict[str, object] | None) -> LuaBatch:
            return LuaBatch(batch_dir, operation, arguments, filename, project_output=staged, review=review_args)

        return await self._execute_with_staging(destination, inputs, operation, result_type, prepare, review)

    async def execute_edit_operation(
        self,
        operation: str,
        arguments: Mapping[str, object],
        filename: str | None = None,
        *,
        destination: FileCondition | None = None,
        inputs: Sequence[FileCondition] = (),
        review: PreparedFrameReview | None = None,
    ) -> EditExecution:
        execution, _ = await self._execute_edit(operation, arguments, _NativeEdit, filename, destination, inputs, review)
        return execution

    async def execute_edit_with_data[T](
        self,
        operation: str,
        arguments: Mapping[str, object],
        result_type: type[T],
        *,
        filename: str | None = None,
        destination: FileCondition | None = None,
        inputs: Sequence[FileCondition] = (),
        review: PreparedFrameReview | None = None,
    ) -> tuple[EditExecution, T]:
        execution, edit = await self._execute_edit(
            operation, arguments, _NativeEditWithData[result_type], filename, destination, inputs, review,
        )
        return execution, edit.data

    async def execute_managed_script(
        self,
        script: str,
        filename: str,
        *,
        review: PreparedFrameReview | None = None,
    ) -> EditExecution:
        """Run a user chunk on a working copy and publish the sprite opened for it."""
        path = Path(native_project_path(filename))
        destination = review.project if review is not None else existing_target(path)
        verify_target(destination)

        def prepare(batch_dir: Path, staged: Path, review_args: dict[str, object] | None) -> LuaBatch:
            working_copy = staged.parent / "input" / staged.name
            working_copy.parent.mkdir()
            source_version, content = read_file(path, destination.role)
            if source_version != destination:
                raise ToolError(f"Project changed before copying: {path}. Re-read before retrying.")
            working_copy.write_bytes(content)
            source = staged.parent / "user-script.lua"
            source.write_text(script, encoding="utf-8", newline="\n")
            return LuaBatch(
                batch_dir, "run_managed_script", {"script": str(source)},
                str(working_copy), project_output=staged, review=review_args,
            )

        execution, _ = await self._execute_with_staging(
            destination, (), "run_managed_script", _NativeEdit, prepare, review,
        )
        return execution


_default_runner = NativeEditRunner()


async def execute_edit_operation(
    operation: str,
    arguments: Mapping[str, object],
    filename: str | None = None,
    *,
    destination: FileCondition | None = None,
    inputs: Sequence[FileCondition] = (),
    review: PreparedFrameReview | None = None,
) -> EditExecution:
    return await _default_runner.execute_edit_operation(
        operation, arguments, filename, destination=destination, inputs=inputs, review=review,
    )


async def execute_edit_with_data[T](
    operation: str,
    arguments: Mapping[str, object],
    result_type: type[T],
    *,
    filename: str | None = None,
    destination: FileCondition | None = None,
    inputs: Sequence[FileCondition] = (),
    review: PreparedFrameReview | None = None,
) -> tuple[EditExecution, T]:
    return await _default_runner.execute_edit_with_data(
        operation, arguments, result_type, filename=filename, destination=destination, inputs=inputs, review=review,
    )


async def execute_managed_script(
    script: str, filename: str, *, review: PreparedFrameReview | None = None,
) -> EditExecution:
    """Run a user chunk on a working copy and publish the sprite opened for it."""
    return await _default_runner.execute_managed_script(script, filename, review=review)
