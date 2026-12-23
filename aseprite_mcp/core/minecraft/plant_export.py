"""Plan and atomically publish Minecraft Java Edition plant textures, models, and blockstates."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..concurrency import reserve_artifacts
from ..contracts import ContractModel
from ..png_encoding import PngEncoding
from ..static_delivery import Definition, Overwrite, Publication, Texture, deliver_static
from .plant import AgeRange, LoadedPlantSource, PlantDiagnostic, PlantModel, PlantModelName, PlantStage, load_plant_source
from .resources import ParsedBlockId
from .version import MinecraftRelease


@dataclass(frozen=True, slots=True)
class PlannedPlantStageExport:
    """Export target paths, resource references, and block model JSON for one growth stage."""

    stage: PlantStage
    reference: str
    texture_file: Path
    model_file: Path
    model_json: dict[str, object]


@dataclass(frozen=True, slots=True)
class PlantExportPlan:
    """Complete verified file publication plan for one Minecraft plant block."""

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


def _stage_name(resource: ParsedBlockId, index: int | None) -> str:
    return resource.resource_path if index is None else f"{resource.resource_path}_stage{index}"


def plan_plant_export(
    source: LoadedPlantSource,
    *,
    block_id: ParsedBlockId,
    output_root: Path,
    model: PlantModel,
) -> PlantExportPlan:
    """Bind each growth stage to its texture and model."""
    planned_stages: list[PlannedPlantStageExport] = []
    variants: dict[str, dict[str, str]] = {}

    for stage in source.stages:
        stage_resource_path = _stage_name(block_id, stage.stage_index if source.is_growth else None)
        reference = f"{block_id.namespace}:block/{stage_resource_path}"
        texture_file = block_id.texture(output_root, stage_resource_path)
        model_file = block_id.model(output_root, stage_resource_path)
        model_json: dict[str, object] = {
            "parent": model.parent_model,
            "textures": {
                model.texture_slot: reference,
            },
        }
        planned_stages.append(PlannedPlantStageExport(
            stage=stage,
            reference=reference,
            texture_file=texture_file,
            model_file=model_file,
            model_json=model_json,
        ))

        if source.is_growth and stage.age_range is not None:
            lo, hi = stage.age_range
            for age_value in range(lo, hi + 1):
                variants[f"{source.growth_property}={age_value}"] = {"model": reference}
        else:
            variants[""] = {"model": reference}

    blockstate_file = block_id.blockstate(output_root)
    blockstate_json: dict[str, object] = {"variants": variants}

    return PlantExportPlan(
        blockstate_file=blockstate_file,
        blockstate_json=blockstate_json,
        stages=tuple(planned_stages),
    )


class PlantExportStage(ContractModel):
    frame_index: int
    stage_index: int
    age_range: list[int] | None = None
    texture: str
    model: str
    texture_file: str
    model_file: str


class PlantExportReceipt(Publication):
    filename: str
    block_id: str
    minecraft_version: str
    resource_pack_format: int
    model_template: PlantModelName
    growth_property: str | None = None
    blockstate_file: str
    stages: list[PlantExportStage]
    diagnostics: list[PlantDiagnostic]


async def deliver_plant(
    filename: str, version: MinecraftRelease, resource: ParsedBlockId, root: Path,
    *, model: PlantModel, frame_index: int | None, tag_name: str, age_ranges: list[AgeRange] | None,
    growth_property: str, dry_run: bool, overwrite: Overwrite, png_encoding: PngEncoding,
) -> PlantExportReceipt:
    paths = [resource.blockstate(root)]
    if age_ranges is not None or frame_index is not None:
        indices = range(len(age_ranges)) if age_ranges is not None else (None,)
        for index in indices:
            name = _stage_name(resource, index)
            paths.extend((resource.texture(root, name), resource.model(root, name)))
    await reserve_artifacts(paths, read_only=dry_run, sidecars=True)

    source = await load_plant_source(
        filename, allow_png=False, frame_index=frame_index, tag_name=tag_name,
        age_ranges=age_ranges, growth_property=growth_property,
    )
    plan = plan_plant_export(source, block_id=resource, output_root=root, model=model)
    delivery = await deliver_static(
        source.filename, root, plan.artifacts(), dry_run=dry_run, overwrite=overwrite, png_encoding=png_encoding,
    )
    stage_receipts = [
        PlantExportStage(
            frame_index=item.stage.frame_index,
            stage_index=item.stage.stage_index,
            age_range=list(item.stage.age_range) if item.stage.age_range is not None else None,
            texture=item.reference,
            model=item.reference,
            texture_file=str(item.texture_file),
            model_file=str(item.model_file),
        )
        for item in plan.stages
    ]
    return PlantExportReceipt(
        filename=source.filename,
        block_id=resource.full_id,
        minecraft_version=version.version,
        resource_pack_format=version.resource_pack_format,
        model_template=model.name,
        growth_property=source.growth_property,
        blockstate_file=str(plan.blockstate_file),
        stages=stage_receipts,
        **delivery.model_dump(),
        diagnostics=list(source.diagnostics),
    )
