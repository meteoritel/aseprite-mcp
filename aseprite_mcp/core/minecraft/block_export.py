"""Bind default-state block models to static slot textures."""

from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from ..concurrency import Reservation, resource_locks
from ..contracts import ContractModel
from ..file_publication import input_file
from ..png_encoding import PngEncoding
from ..static_delivery import Overwrite, Publication, StaticDelivery
from ..static_textures import TextureDiagnostic
from .block import TEMPLATES, BlockTemplate, load_block
from .resources import ParsedBlockId
from .version import MinecraftRelease


class SlotTexture(ContractModel):
    texture: str
    texture_file: str


class BlockExportReceipt(Publication):
    filename: str
    template: BlockTemplate
    face_size: int
    block_id: str
    minecraft_version: str
    resource_pack_format: int
    parent: str
    model: str
    model_file: str
    blockstate_file: str
    default_variant: str
    textures: dict[str, SlotTexture]
    faces: dict[str, str]
    particle_slot: str
    diagnostics: list[TextureDiagnostic]


async def deliver_block(
    filename: str, template: BlockTemplate, version: MinecraftRelease, resource: ParsedBlockId, root: Path,
    *, particle_slot: str | None, dry_run: bool, overwrite: Overwrite, png_encoding: PngEncoding,
) -> BlockExportReceipt:
    rule = TEMPLATES[template]
    particle = particle_slot if particle_slot is not None else rule.particle
    if particle not in rule.origins:
        raise ToolError(f"particle_slot must be a template slot: {', '.join(rule.origins)}")

    name = resource.resource_path
    parent = f"minecraft:block/{template}"
    model = f"{resource.namespace}:block/{name}"
    model_file = resource.model(root, name)
    state_file = resource.blockstate(root)
    textures = {}
    bindings = {}
    paths = {}
    for slot in rule.origins:
        texture_name = name if template == "cube_all" else f"{name}_{slot}"
        path = resource.texture(root, texture_name)
        reference = f"{resource.namespace}:block/{texture_name}"
        textures[slot] = SlotTexture(texture=reference, texture_file=str(path))
        bindings[slot] = reference
        paths[slot] = path

    if particle_slot is not None or template == "cube":
        bindings["particle"] = f"#{particle}"

    async def prepare(locks: Reservation):
        source = locks.source(filename)
        source_input = input_file(Path(source), "filename")
        delivery = StaticDelivery(
            locks, root, [*paths.values(), model_file, state_file], inputs=(source_input,), dry_run=dry_run,
        )
        return source_input, delivery

    async with resource_locks.prepare(prepare) as (source, delivery):
        block = await load_block(source, template)
        images = [block.images[slot] for slot in paths]
        model_json = {"parent": parent, "textures": bindings}
        state_json = {"variants": {"": {"model": model}}}
        publication = delivery.publish(
            [*images, model_json, state_json], overwrite=overwrite, png_encoding=png_encoding,
        )
    return BlockExportReceipt(
        **publication.model_dump(), filename=block.filename, template=template, face_size=block.size,
        block_id=resource.full_id, minecraft_version=version.version, resource_pack_format=version.resource_pack_format,
        parent=parent, model=model, model_file=str(model_file), blockstate_file=str(state_file),
        default_variant=model, textures=textures, faces=rule.faces, particle_slot=particle,
        diagnostics=block.diagnostics,
    )
