"""Plan and atomically publish Minecraft Java Edition plant textures, models, and blockstates."""

from __future__ import annotations

from dataclasses import dataclass
import json
from ntpath import isreserved
from pathlib import Path
import re
import tempfile

from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError

from .file_publication import FileReplacement, publish_files, require_distinct_paths
from .minecraft_plant import LoadedPlantSource, PlantModel, PlantStage
from .minecraft_version import MinecraftPlantVersion
from .minecraft_texture import check_static_sidecar

_RESOURCE_SEGMENT_RE = re.compile(r"^[a-z0-9._-]+$")
_PLANT_SIDECAR_ADVICE = (
    "Remove or repair the conflicting .png.mcmeta file, or export to a different block_id or output_directory."
)


@dataclass(frozen=True, slots=True)
class ParsedBlockId:
    """Validated full Minecraft Java Edition block resource identifier (<namespace>:<path>)."""

    namespace: str
    resource_path: str

    @property
    def full_id(self) -> str:
        return f"{self.namespace}:{self.resource_path}"


@dataclass(frozen=True, slots=True)
class PlannedPlantStageExport:
    """Export target paths, resource references, and block model JSON for one growth stage."""

    stage: PlantStage
    texture_ref: str
    model_ref: str
    texture_file: Path
    model_file: Path
    model_json: dict[str, object]


@dataclass(frozen=True, slots=True)
class PlantExportPlan:
    """Complete verified file publication plan for one Minecraft plant block."""

    block_id: ParsedBlockId
    version: MinecraftPlantVersion
    model: PlantModel
    blockstate_file: Path
    blockstate_json: dict[str, object]
    stages: tuple[PlannedPlantStageExport, ...]

    @property
    def target_files(self) -> list[Path]:
        files: list[Path] = []
        for stage in self.stages:
            files.append(stage.texture_file)
            files.append(stage.model_file)
        files.append(self.blockstate_file)
        return files


def _validate_resource_segment(segment: str, context: str) -> None:
    if (
        not _RESOURCE_SEGMENT_RE.fullmatch(segment)
        or segment in (".", "..")
        or isreserved(segment)
        or isreserved(f"{segment}.png")
        or isreserved(f"{segment}.json")
    ):
        raise ToolError(f"Invalid Minecraft {context} segment {segment!r}: use lowercase [a-z0-9._-] without reserved names")


def parse_block_id(block_id: str) -> ParsedBlockId:
    """Parse and validate a full Minecraft block resource ID such as 'example:crops/tomato'."""
    parts = block_id.split(":")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ToolError(
            f"Invalid block_id {block_id!r}: expected '<namespace>:<path>', such as 'example:tomato' or 'example:crops/tomato'"
        )
    namespace, resource_path = parts
    _validate_resource_segment(namespace, "namespace")

    if resource_path.endswith((".png", ".json")):
        raise ToolError(
            f"Invalid block_id {block_id!r}: omit file extensions (.png/.json) from the resource path"
        )
    segments = resource_path.split("/")
    for segment in segments:
        _validate_resource_segment(segment, "resource path")

    return ParsedBlockId(namespace=namespace, resource_path=resource_path)


def blockstate_lock_path(output_root: Path, block_id: str) -> Path | None:
    """Best-effort blockstate target path used by concurrency lock planning."""
    try:
        parsed = parse_block_id(block_id)
    except ToolError:
        return None
    return (output_root / "assets" / parsed.namespace / "blockstates" / f"{parsed.resource_path}.json").resolve()


def plan_plant_export(
    source: LoadedPlantSource,
    *,
    block_id: str,
    output_root: Path,
    version: MinecraftPlantVersion,
    model: PlantModel,
) -> PlantExportPlan:
    """Compute and validate all output paths, JSON payloads, and static sidecar preconditions."""
    parsed_id = parse_block_id(block_id)
    resolved_root = output_root.resolve()
    profile = version.profile
    assets_root = resolved_root / "assets" / parsed_id.namespace

    planned_stages: list[PlannedPlantStageExport] = []
    variants: dict[str, dict[str, str]] = {}

    for stage in source.stages:
        stage_resource_path = (
            f"{parsed_id.resource_path}_stage{stage.stage_index}"
            if source.is_growth
            else parsed_id.resource_path
        )
        texture_ref = f"{parsed_id.namespace}:block/{stage_resource_path}"
        model_ref = f"{parsed_id.namespace}:block/{stage_resource_path}"
        texture_file = (assets_root / profile.textures_dir / f"{stage_resource_path}.png").resolve()
        model_file = (assets_root / profile.models_dir / f"{stage_resource_path}.json").resolve()
        model_json: dict[str, object] = {
            "parent": model.parent_model,
            "textures": {
                model.texture_slot: texture_ref,
            },
        }
        planned_stages.append(PlannedPlantStageExport(
            stage=stage,
            texture_ref=texture_ref,
            model_ref=model_ref,
            texture_file=texture_file,
            model_file=model_file,
            model_json=model_json,
        ))

        if source.is_growth and stage.age_range is not None:
            lo, hi = stage.age_range
            for age_value in range(lo, hi + 1):
                variants[f"{source.growth_property}={age_value}"] = {"model": model_ref}
        else:
            variants[""] = {"model": model_ref}

    blockstate_file = (assets_root / profile.blockstates_dir / f"{parsed_id.resource_path}.json").resolve()
    blockstate_json: dict[str, object] = {"variants": variants}

    plan = PlantExportPlan(
        block_id=parsed_id,
        version=version,
        model=model,
        blockstate_file=blockstate_file,
        blockstate_json=blockstate_json,
        stages=tuple(planned_stages),
    )

    destinations = set(plan.target_files)
    for target in plan.target_files:
        if not target.is_relative_to(resolved_root):
            raise ToolError(f"Plant export output is outside output_directory: {target}")
        if any(parent in destinations for parent in target.parents):
            raise ToolError(f"Plant export output conflicts with a destination directory: {target}")

    require_distinct_paths([Path(source.filename), *plan.target_files])
    for planned_stage in plan.stages:
        sidecar = Path(f"{planned_stage.texture_file}.mcmeta")
        check_static_sidecar(sidecar, advice=_PLANT_SIDECAR_ADVICE)

    return plan


def publish_plant_export(source: LoadedPlantSource, plan: PlantExportPlan) -> list[str]:
    """Stage all PNG and JSON artifacts, verify PNG integrity, and publish atomically."""
    expected_size = (source.canvas_size, source.canvas_size)
    try:
        with tempfile.TemporaryDirectory(prefix="aseprite-plant-export-") as staging_dir:
            staging = Path(staging_dir)
            replacements: list[FileReplacement] = []
            for planned_stage in plan.stages:
                staged_png = staging / f"stage-{planned_stage.stage.stage_index}.png"
                planned_stage.stage.image.save(staged_png)
                with Image.open(staged_png) as verified:
                    verified.load()
                    if verified.size != expected_size:
                        raise ToolError(
                            f"Staged PNG dimensions {verified.size} do not match expected {expected_size}"
                        )
                replacements.append(FileReplacement(staged_png, planned_stage.texture_file))

                staged_model = staging / f"stage-{planned_stage.stage.stage_index}.model.json"
                staged_model.write_text(
                    json.dumps(planned_stage.model_json, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                replacements.append(FileReplacement(staged_model, planned_stage.model_file))

            staged_blockstate = staging / "blockstate.json"
            staged_blockstate.write_text(
                json.dumps(plan.blockstate_json, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            replacements.append(FileReplacement(staged_blockstate, plan.blockstate_file))

            publish_files(replacements)
            return [str(item.target) for item in replacements]
    except OSError as exc:
        raise ToolError(f"Could not stage plant export for '{plan.block_id.full_id}': {exc}") from exc
