"""Serialize the reviewed faces, blockstate and sampled textures as one static delivery."""

from collections.abc import Collection
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ..concurrency import Reservation, resource_locks
from ..png_encoding import PngEncoding
from ..static_delivery import Overwrite, Publication, StaticDelivery
from .block_export import SlotTexture
from .custom_block import Bindings, ModelElement, ModelPlan, RenderLayer, UVDetail, format_uv_mappings
from .geometry import HORIZONTAL_FACINGS, HorizontalFacing, facing_y_rotation, projected_uv
from .model_spec import ModelRequest, resolve_model_input
from .model_textures import ModelReport, load_model
from .resources import ParsedBlockId

ModLoader = Literal["vanilla", "fabric", "neoforge"]
StateMode = Literal["default", "facing"]


class ModelExportReceipt(ModelReport, Publication):
    block_id: str
    model: str = Field(description="Namespaced Minecraft model resource ID, e.g. 'example:block/window'.")
    model_file: str
    blockstate_file: str
    blockstate: StateMode
    textures: dict[str, SlotTexture]
    particle_slot: str
    mod_loader: ModLoader
    rendering_hints: list[str]


def _element_document(element: ModelElement, *, multi_axis: bool) -> dict:
    faces = {}
    for face in element.faces:
        name = face.quad.direction
        entry = {"texture": f"#{face.slot}"}
        if face.uv != projected_uv(element.start, element.end, name):
            entry["uv"] = list(face.uv)
        if face.rotation:
            entry["rotation"] = face.rotation
        if face.cullface:
            entry["cullface"] = face.cullface
        faces[name] = entry
    document = {"from": list(element.start), "to": list(element.end), "faces": faces}
    if rotation := element.rotation:
        angles = {axis: n for axis, n in zip("xyz", rotation.angles, strict=True) if n}
        transform = {"origin": list(rotation.origin)}
        if multi_axis:
            transform.update(angles)
        else:
            (axis, angle), = angles.items()
            transform.update(axis=axis, angle=angle)
        if rotation.rescale:
            transform["rescale"] = True
        document["rotation"] = transform
    return document


def model_document(
    plan: ModelPlan, textures: dict[str, SlotTexture], loader: ModLoader, layer: RenderLayer,
) -> dict:
    bindings = {}
    for name, target in textures.items():
        if plan.bindings[name].force_translucent:
            bindings[name] = {"sprite": target.texture, "force_translucent": True}
        else:
            bindings[name] = target.texture
    bindings["particle"] = f"#{next(iter(textures))}"
    multi_axis = "multi_axis" in plan.version.verified
    document = {
        "textures": bindings,
        "elements": [_element_document(item, multi_axis=multi_axis) for item in plan.elements],
    }
    if loader == "neoforge":
        document["render_type"] = f"minecraft:{layer}"
    return document


def _blockstate(model: str, mode: StateMode, front_facing: HorizontalFacing = "north") -> dict:
    if mode == "default":
        return {"variants": {"": {"model": model}}}
    variants: dict[str, dict[str, object]] = {}
    for target in HORIZONTAL_FACINGS:
        angle = facing_y_rotation(front_facing, target)
        entry: dict[str, object] = {"model": model}
        if angle:
            entry["y"] = angle
        variants[f"facing={target}"] = entry
    return {"variants": variants}


def _rendering_hints(plan: ModelPlan, loader: ModLoader, layer: RenderLayer, blockstate: StateMode) -> list[str]:
    hints = []
    if blockstate == "facing":
        mapping = ", ".join(
            f"{direction}={facing_y_rotation(plan.front_facing, direction)}deg"
            for direction in HORIZONTAL_FACINGS
        )
        hints.append(
            f"Horizontal facing assumes model front faces {plan.front_facing} ({mapping}). "
            "Set front_facing if the authored front faces another horizontal direction."
        )
    if "texture_object" in plan.version.verified:
        hints.append("Java selects each sprite's pass from Alpha and force_translucent.")
    elif loader == "fabric":
        hints.append(f"Register the {layer} layer on the client using Fabric BlockRenderLayerMap.")
    elif loader == "neoforge":
        hints.append(f"The model declares render_type=minecraft:{layer}.")
    elif layer != "solid":
        hints.append(f"Use a block registered for {layer}. Vanilla model JSON alone cannot switch its render layer.")
    if plan.preset != "cube" or layer != "solid":
        hints.append("For mod blocks, check .noOcclusion() and define a shape matching the model.")
    if layer != "solid":
        hints.append("Use skipRendering for adjacent matching glass faces. Keep exposed and inset faces visible.")
    return hints


async def deliver_model(
    filename: str, request: ModelRequest, resource: ParsedBlockId, root: Path, *,
    textures: Bindings | None, mod_loader: ModLoader, blockstate: StateMode,
    dry_run: bool, overwrite: Overwrite, png_encoding: PngEncoding, uv_detail: UVDetail = "summary",
) -> ModelExportReceipt:
    name = resource.resource_path
    model = f"{resource.namespace}:block/{name}"
    model_file = resource.model(root, name)
    state_file = resource.blockstate(root)

    def reserve_targets(locks: Reservation, slots: Collection[str]):
        targets = {}
        paths = []
        for slot in slots:
            leaf = name if len(slots) == 1 else f"{name}_{slot}"
            path = resource.texture(root, leaf)
            paths.append(path)
            targets[slot] = SlotTexture(texture=f"{resource.namespace}:block/{leaf}", texture_file=str(path))
        delivery = StaticDelivery(locks, root, [*paths, model_file, state_file], dry_run=dry_run)
        return targets, delivery

    async def prepare(locks: Reservation):
        # Explicit boxes name every output before we need the native project settings.
        if request.known_slots is not None:
            targets, delivery = reserve_targets(locks, request.known_slots)
            resolved = await resolve_model_input(locks, filename, request, textures)
        else:
            resolved = await resolve_model_input(locks, filename, request, textures)
            targets, delivery = reserve_targets(locks, resolved.plan.bindings)
        return resolved, targets, delivery

    async with resource_locks.prepare(prepare) as (resolved, targets, delivery):
        plan = resolved.plan
        source = await load_model(resolved)
        destination_paths = {p.resolve() for p in delivery.targets}
        for slot_name, slot in source.report.slots.items():
            if slot.texture_file and Path(slot.texture_file).resolve() in destination_paths:
                raise ToolError(
                    f"Output path collides with input texture for slot '{slot_name}': {slot.texture_file}"
                )
        layer = source.report.render_layer
        images = [source.images[slot] for slot in targets]
        model_json = model_document(plan, targets, mod_loader, layer)
        state_json = _blockstate(model, blockstate, plan.front_facing)
        publication = delivery.publish(
            source.report.filename, [*images, model_json, state_json], overwrite=overwrite, png_encoding=png_encoding,
        )
    report = source.report.model_copy(update={"uv_mappings": format_uv_mappings(source.report.uv_mappings, uv_detail)})
    return ModelExportReceipt(
        **report.model_dump(), **publication.model_dump(), block_id=resource.full_id,
        model=model, model_file=str(model_file), blockstate_file=str(state_file), blockstate=blockstate,
        textures=targets, particle_slot=next(iter(targets)), mod_loader=mod_loader,
        rendering_hints=_rendering_hints(plan, mod_loader, layer, blockstate),
    )
