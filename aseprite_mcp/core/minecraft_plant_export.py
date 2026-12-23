"""Plan and atomically publish Minecraft Java Edition plant textures, models, and blockstates."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .minecraft_plant import LoadedPlantSource, PlantModel, PlantStage
from .minecraft_resources import ParsedBlockId, parse_block_id
from .minecraft_version import MinecraftPlantVersion
from .static_delivery import Definition, Texture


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


    def artifacts(self) -> list[Texture | Definition]:
        items: list[Texture | Definition] = []
        for entry in self.stages:
            items.append(Texture(entry.texture_file, entry.stage.image))
            items.append(Definition(entry.model_file, entry.model_json))
        items.append(Definition(self.blockstate_file, self.blockstate_json))
        return items


def plan_plant_export(
    source: LoadedPlantSource,
    *,
    block_id: str,
    output_root: Path,
    version: MinecraftPlantVersion,
    model: PlantModel,
) -> PlantExportPlan:
    """Bind each growth stage to its texture and model."""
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
        texture_file = (assets_root / profile.textures_dir / f"{stage_resource_path}.png")
        model_file = (assets_root / profile.models_dir / f"{stage_resource_path}.json")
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

    blockstate_file = (assets_root / profile.blockstates_dir / f"{parsed_id.resource_path}.json")
    blockstate_json: dict[str, object] = {"variants": variants}

    return PlantExportPlan(
        block_id=parsed_id,
        version=version,
        model=model,
        blockstate_file=blockstate_file,
        blockstate_json=blockstate_json,
        stages=tuple(planned_stages),
    )
