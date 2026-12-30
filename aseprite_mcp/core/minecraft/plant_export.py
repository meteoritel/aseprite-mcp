"""Plan and publish Minecraft Java Edition plant textures, models, and blockstates."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from ..concurrency import Reservation, resource_locks
from ..contracts import ContractModel
from ..file_publication import input_file
from ..inspection import read_sprite_info, select_frames
from ..png_encoding import PngEncoding
from ..static_delivery import Overwrite, Publication, StaticDelivery
from .plant import AgeRange, PlantDiagnostic, PlantModel, PlantModelName, is_native_project_path, load_plant_source
from .resources import ParsedBlockId
from .version import MinecraftRelease


@dataclass(frozen=True, slots=True)
class PlannedPlantStageExport:
    reference: str
    texture_file: Path
    model_file: Path


def plan_plant_export(
    resource: ParsedBlockId, root: Path, stage_count: int, *, growth: bool,
) -> list[PlannedPlantStageExport]:
    stages = []
    for index in range(stage_count):
        name = resource.resource_path
        if growth:
            name += f"_stage{index}"
        stages.append(PlannedPlantStageExport(
            reference=f"{resource.namespace}:block/{name}",
            texture_file=resource.texture(root, name),
            model_file=resource.model(root, name),
        ))
    return stages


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
    blockstate = resource.blockstate(root)

    async def prepare(locks: Reservation):
        path = locks.source(filename)
        if not is_native_project_path(path):
            raise ToolError("export_minecraft_plant requires a native .aseprite or .ase project")
        source_input = input_file(Path(path), "filename")
        if age_ranges is not None:
            count = len(age_ranges)
        elif frame_index is not None:
            count = 1
        else:
            frames, _ = select_frames(await read_sprite_info(path), tag_name=tag_name)
            count = len(frames)
        stages = plan_plant_export(resource, root, count, growth=age_ranges is not None or count > 1)
        targets = [target for stage in stages for target in (stage.texture_file, stage.model_file)]
        delivery = StaticDelivery(locks, root, [*targets, blockstate], inputs=(source_input,), dry_run=dry_run)
        return source_input, stages, delivery

    async with resource_locks.prepare(prepare) as (project, stages, delivery):
        source = await load_plant_source(
            project, frame_index=frame_index, tag_name=tag_name, age_ranges=age_ranges, growth_property=growth_property,
        )
        variants = {}
        contents = []
        stage_receipts = []
        for stage, target in zip(source.stages, stages, strict=True):
            contents.append(stage.image)
            contents.append({"parent": model.parent_model, "textures": {model.texture_slot: target.reference}})
            if stage.age_range is None:
                variants[""] = {"model": target.reference}
            else:
                lo, hi = stage.age_range
                for age in range(lo, hi + 1):
                    variants[f"{source.growth_property}={age}"] = {"model": target.reference}

            stage_receipts.append(PlantExportStage(
                frame_index=stage.frame_index, stage_index=stage.stage_index,
                age_range=list(stage.age_range) if stage.age_range is not None else None,
                texture=target.reference, model=target.reference,
                texture_file=str(target.texture_file), model_file=str(target.model_file),
            ))
        contents.append({"variants": variants})
        publication = delivery.publish(contents, overwrite=overwrite, png_encoding=png_encoding)
    return PlantExportReceipt(
        filename=source.filename,
        block_id=resource.full_id,
        minecraft_version=version.version,
        resource_pack_format=version.resource_pack_format,
        model_template=model.name,
        growth_property=source.growth_property,
        blockstate_file=str(blockstate),
        stages=stage_receipts,
        **publication.model_dump(),
        diagnostics=list(source.diagnostics),
    )
