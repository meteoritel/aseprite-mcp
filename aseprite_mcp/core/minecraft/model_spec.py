"""Resolve Minecraft model settings once for project storage, sampling and workflow replay."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cached_property
import json
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BeforeValidator, ValidationError, model_validator

from ..concurrency import Reservation
from ..contracts import ContractModel, NonEmptyStr, PositiveInt, Region
from ..editing import NATIVE_EXTENSIONS
from ..file_publication import FileCondition, input_file
from ..operations import run_operation
from ..state import get_active_file
from .custom_block import (
    Bindings, Elements, ModelElementSpec, ModelPlan, ModelPreset, ModelSourceKind, ModelSpecSource,
    box_model_slots, plan_model,
)
from .geometry import HorizontalFacing, UVMode
from .model_loader import load_model_json_plan
from .version import DEFAULT_MINECRAFT_VERSION


class EmbeddedModelSpec(ContractModel):
    schema_version: Literal[1] = 1
    source_kind: ModelSourceKind
    minecraft_version: NonEmptyStr
    uv_mode: UVMode = "auto_relative"
    front_facing: HorizontalFacing = "north"
    preset: ModelPreset | None = None
    elements: list[ModelElementSpec] | None = None
    model_path: NonEmptyStr | None = None
    resource_roots: list[NonEmptyStr] | None = None
    texture_size: PositiveInt = 16
    uv_guide_layer: NonEmptyStr | None = None

    @model_validator(mode="after")
    def check_source_payload(self) -> Self:
        if self.source_kind == "preset" and self.preset is None:
            raise ValueError("Embedded preset spec requires preset")
        if self.source_kind == "elements" and not self.elements:
            raise ValueError("Embedded elements spec requires elements")
        if self.source_kind == "model_json" and self.model_path is None:
            raise ValueError("Embedded model_json spec requires model_path")
        return self


def parse_embedded_model_spec(raw: str) -> EmbeddedModelSpec:
    """Validate an embedded Aseprite model spec string at the boundary."""
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ToolError(f"Embedded Minecraft model spec is not valid JSON: {exc}") from exc
    if not isinstance(decoded, dict):
        raise ToolError("Embedded Minecraft model spec must be a JSON object")
    version = decoded.get("schema_version")
    if version != 1:
        raise ToolError(
            f"Unsupported embedded Minecraft model spec schema_version={version!r}; expected 1."
        )
    try:
        return EmbeddedModelSpec.model_validate(decoded)
    except ValidationError as exc:
        raise ToolError(f"Invalid embedded Minecraft model spec: {exc}") from exc


class NativeSliceBounds(ContractModel):
    name: str
    x: int
    y: int
    width: int
    height: int

    def to_region(self) -> Region:
        return Region(x=self.x, y=self.y, width=self.width, height=self.height)


class NativeTopLayer(ContractModel):
    name: str
    is_group: bool
    is_image: bool


class NativeProjectState(ContractModel):
    width: int
    height: int
    frames: int
    color_mode: Literal["rgb", "other"]
    slices: list[NativeSliceBounds]
    top_layers: list[NativeTopLayer]
    model_spec: Annotated[EmbeddedModelSpec, BeforeValidator(parse_embedded_model_spec)] | None = None


async def read_native_model_project_state(filename: str) -> NativeProjectState:
    return await run_operation("read_model_spec", {}, NativeProjectState, filename=filename)


@dataclass(frozen=True, kw_only=True)
class ModelRequest:
    preset: ModelPreset | None = None
    elements: Elements | None = None
    model_path: str | None = None
    resource_roots: list[str] | None = None
    uv_mode: UVMode | None = None
    minecraft_version: str | None = None
    front_facing: HorizontalFacing | None = None

    @property
    def has_shape(self) -> bool:
        return self.preset is not None or self.elements is not None or self.model_path is not None

    @cached_property
    def known_slots(self) -> tuple[str, ...] | None:
        if self.preset is None and self.elements is None:
            return None
        return box_model_slots(self.preset, self.elements)

    def has_standalone_pngs(self, textures: Bindings | None) -> bool:
        if not textures or any(binding.png_path is None for binding in textures.values()):
            return False
        if self.known_slots is not None:
            return all(slot in textures for slot in self.known_slots)
        # Without explicit geometry, only the default cube can stand alone.
        return self.resource_roots is None and textures.keys() == set(box_model_slots(None, None))

    def resolve(
        self, locks: Reservation, embedded: EmbeddedModelSpec | None = None, *,
        filename: str | None = None, textures: Bindings | None = None,
    ) -> ResolvedModel:
        version = self.minecraft_version
        if version is None:
            version = embedded.minecraft_version if embedded is not None else DEFAULT_MINECRAFT_VERSION
        facing = self.front_facing or (embedded.front_facing if embedded is not None else "north")
        uv_mode = self.uv_mode or (embedded.uv_mode if embedded is not None else "auto_relative")

        preset, elements, model_path = self.preset, self.elements, self.model_path
        roots = self.resource_roots
        source: ModelSpecSource = "explicit"
        if embedded is not None and not self.has_shape:
            source = "embedded"
            preset, elements, model_path = embedded.preset, embedded.elements, embedded.model_path
            if roots is None:
                roots = embedded.resource_roots

        if roots is not None and model_path is None:
            raise ToolError("resource_roots requires model_path")

        if model_path is not None:
            plan = load_model_json_plan(
                locks, model_path, minecraft_version=version, resource_roots=roots, textures=textures,
                front_facing=facing, spec_source=source,
            )
        else:
            plan = plan_model(
                version, preset, elements, textures, uv_mode,
                front_facing=facing, spec_source=source,
            )
        png_paths = {}
        for name, binding in plan.bindings.items():
            if binding.png_path is None:
                continue
            path = Path(locks.source(binding.png_path, anchor=False))
            if path.suffix.lower() != ".png":
                raise ToolError(f"textures.{name}.png_path must point to a .png file: '{path}'")
            png_paths[name] = path
        return ResolvedModel(plan, elements, roots, self, filename, png_paths, plan.inputs)


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    plan: ModelPlan
    elements: Elements | None
    resource_roots: list[str] | None
    request: ModelRequest
    filename: str | None
    png_paths: dict[str, Path]
    inputs: tuple[FileCondition, ...] = ()

    def for_project(self, *, texture_size: int, uv_guide_layer: str | None) -> EmbeddedModelSpec:
        plan = self.plan
        return EmbeddedModelSpec(
            source_kind=plan.source_kind, minecraft_version=plan.version.version,
            uv_mode=plan.uv_mode, front_facing=plan.front_facing,
            preset=plan.preset, elements=self.elements,
            model_path=str(plan.model_path) if plan.model_path is not None else None,
            resource_roots=self.resource_roots, texture_size=texture_size, uv_guide_layer=uv_guide_layer,
        )

    def replay_arguments(self) -> dict[str, Any]:
        plan = self.plan
        args: dict[str, Any] = {}
        if self.filename is not None:
            args["filename"] = self.filename
        if plan.spec_source == "embedded":
            # Keep the geometry live across edits, including explicit overrides equal to tool defaults.
            overrides = {
                "minecraft_version": self.request.minecraft_version,
                "front_facing": self.request.front_facing,
                "uv_mode": self.request.uv_mode,
                "resource_roots": self.request.resource_roots,
            }
            args.update((key, value) for key, value in overrides.items() if value is not None)
            return args

        args.update(minecraft_version=plan.version.version, front_facing=plan.front_facing)
        if plan.model_path is not None:
            args["model_path"] = str(plan.model_path)
            if self.resource_roots is not None:
                args["resource_roots"] = self.resource_roots
            return args

        args["uv_mode"] = plan.uv_mode
        if plan.preset is not None:
            args["preset"] = plan.preset
        else:
            assert self.elements is not None
            args["elements"] = [
                box.model_dump(mode="json", by_alias=True, exclude_defaults=True) for box in self.elements
            ]
        return args


async def resolve_model_input(
    locks: Reservation, filename: str, request: ModelRequest, textures: Bindings | None,
) -> ResolvedModel:
    """Bind the same source for spec inheritance, texture sampling and replay."""
    if not filename:
        if request.model_path is not None:
            needs_project = textures is not None and any(
                binding.slice_name or binding.group for binding in textures.values()
            )
        else:
            needs_project = not request.has_standalone_pngs(textures) and get_active_file() is not None
        if not needs_project:
            return request.resolve(locks, textures=textures)

    source = locks.source(filename, anchor=Path(filename).suffix.lower() in NATIVE_EXTENSIONS)
    if Path(source).suffix.lower() not in NATIVE_EXTENSIONS:
        return request.resolve(locks, filename=source, textures=textures)

    project_input = input_file(Path(source), "filename")
    state = await read_native_model_project_state(source)
    resolved = request.resolve(locks, state.model_spec, filename=source, textures=textures)
    return replace(resolved, inputs=(project_input, *resolved.inputs))
