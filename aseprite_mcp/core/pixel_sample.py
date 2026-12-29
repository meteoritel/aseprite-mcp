"""Read and validate native frame and cel samples."""

from dataclasses import dataclass
from pathlib import Path
import tempfile
from typing import Literal

from PIL import Image
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from .contracts import ContractModel, LayerPath, LayerRef, Region
from .operations import run_operation
from .region_read import MAX_REGION_PIXELS, RegionBudgetError, check_region_budget, read_region_rgba

MAX_LAYER_REVIEW_PIXELS = 65_536


class LayerSample(ContractModel):
    layer_name: LayerPath
    has_cel: bool


class ReviewSample(ContractModel):
    region: Region
    layers: list[LayerSample] = Field(default_factory=list)


class SamplingBudgetRejection(ContractModel):
    kind: Literal["region_pixels", "layer_pixels", "raw_pixels", "cel_pixels"]
    region: Region
    layer_count: int = 0
    required_pixels: int
    max_pixels: int


class SampleBudgetResult(ContractModel):
    budget_exceeded: SamplingBudgetRejection


class _CelSampleMetadata(ContractModel):
    region: Region
    sampled_region: Region
    layer_name: LayerPath
    present: list[bool]


@dataclass(frozen=True, slots=True)
class CelSamples:
    region: Region
    sampled_region: Region
    layer_name: LayerPath
    frames: dict[int, bytes]


async def sample_cels(
    filename: str, layer_name: LayerRef, start_frame: int, end_frame: int | None, region: Region | None,
    *, max_pixels: int, margin: int = 0,
) -> CelSamples:
    if region is not None:
        check_region_budget(_with_margin(region, margin), max_pixels)
    with tempfile.TemporaryDirectory(prefix="aseprite-cel-sample-") as staging:
        directory = Path(staging)
        metadata = await run_operation("sample_cels", {
            "directory": staging, "layer_name": layer_name, "start_frame": start_frame,
            "end_frame": end_frame, "region": region.model_dump() if region is not None else None,
            "max_pixels": max_pixels, "margin": margin,
        }, _CelSampleMetadata | SampleBudgetResult, filename=filename)
        if isinstance(metadata, SampleBudgetResult):
            rejection = metadata.budget_exceeded
            if margin == 0 and end_frame == start_frame:
                raise RegionBudgetError(rejection.region, rejection=rejection)
            raise RegionBudgetError(
                rejection.region,
                "Cel samples exceed the pixel budget. Choose a smaller region or frame range.",
                rejection=rejection,
            )
        if region is not None and metadata.region != region:
            raise ToolError("Aseprite returned an unexpected cel region")
        if metadata.sampled_region != _with_margin(metadata.region, margin):
            raise ToolError("Aseprite returned an unexpected padded cel region")
        if end_frame is not None and len(metadata.present) != end_frame - start_frame + 1:
            raise ToolError("Aseprite returned incomplete cel sample metadata")
        frames = {
            frame: read_region_rgba(directory / f"cel-{frame}.rgba", metadata.sampled_region)
            for frame, exists in enumerate(metadata.present, start_frame) if exists
        }
        return CelSamples(metadata.region, metadata.sampled_region, metadata.layer_name, frames)


def _with_margin(region: Region, margin: int) -> Region:
    return Region(x=region.x - margin, y=region.y - margin,
                  width=region.width + 2 * margin, height=region.height + 2 * margin)


def review_sample_arguments(
    frame_index: int, region: Region | None, refs: list[LayerRef], directory: Path, *, max_pixels: int | None,
) -> dict[str, object]:
    return {
        "frame_index": frame_index,
        "region": region.model_dump() if region is not None else None,
        "refs": refs,
        "directory": str(directory),
        "max_layer_pixels": max_pixels,
        "max_raw_pixels": MAX_REGION_PIXELS,
    }


def read_frame_sample(
    sample: ReviewSample, directory: Path, expected_region: Region | None, layer_count: int,
) -> tuple[ReviewSample, bytes, list[bytes | None]]:
    if expected_region is not None and sample.region != expected_region:
        raise ToolError("Aseprite returned an unexpected sample region")
    if len(sample.layers) != layer_count:
        raise ToolError("Aseprite returned incomplete frame review metadata")
    cels = [
        read_region_rgba(directory / f"cel-{index}.rgba", sample.region) if layer.has_cel else None
        for index, layer in enumerate(sample.layers, 1)
    ]
    try:
        with Image.open(directory / "composite.png", formats=["PNG"]) as image:
            if image.size != (sample.region.width, sample.region.height):
                raise ToolError("Aseprite returned unexpected composite dimensions")
            return sample, image.convert("RGBA").tobytes(), cels
    except OSError as exc:
        raise ToolError(f"Aseprite did not save a readable composite PNG: {exc}") from exc


async def sample_frame(
    filename: str, frame_index: int, region: Region | None, refs: list[LayerRef], *, max_pixels: int | None,
) -> tuple[ReviewSample, bytes, list[bytes | None]]:
    with tempfile.TemporaryDirectory(prefix="aseprite-frame-sample-") as staging:
        directory = Path(staging)
        arguments = review_sample_arguments(frame_index, region, refs, directory, max_pixels=max_pixels)
        sample = await run_operation("sample_frame", arguments, ReviewSample | SampleBudgetResult, filename=filename)
        if isinstance(sample, SampleBudgetResult):
            rejection = sample.budget_exceeded
            raise RegionBudgetError(rejection.region, rejection=rejection)
        return read_frame_sample(sample, directory, region, len(refs))
