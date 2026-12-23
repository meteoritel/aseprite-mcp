"""Bind default-state block models to static slot textures."""

from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from .contracts import ContractModel
from .minecraft_block import BlockDiagnostic, BlockSource, BlockTemplate
from .minecraft_resources import ParsedBlockId
from .minecraft_version import MinecraftVersionEntry
from .static_delivery import Definition, Overwrite, Publication, Texture, deliver_static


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
    diagnostics: list[BlockDiagnostic]


async def deliver_block(
    block: BlockSource, version: MinecraftVersionEntry, resource: ParsedBlockId, root: Path,
    *, particle_slot: str | None, dry_run: bool, overwrite: Overwrite,
) -> BlockExportReceipt:
    rule = block.rule
    particle = particle_slot if particle_slot is not None else rule.particle
    if particle not in rule.origins:
        raise ToolError(f"particle_slot must be a template slot: {', '.join(rule.origins)}")

    assets = root / "assets" / resource.namespace
    name = resource.resource_path
    parent = f"minecraft:block/{block.template}"
    model = f"{resource.namespace}:block/{name}"
    model_file = assets / "models" / "block" / f"{name}.json"
    state_file = assets / "blockstates" / f"{name}.json"
    textures = {}
    bindings = {}
    items: list[Texture | Definition] = []
    for slot in rule.origins:
        texture_name = name if block.template == "cube_all" else f"{name}_{slot}"
        path = assets / "textures" / "block" / f"{texture_name}.png"
        reference = f"{resource.namespace}:block/{texture_name}"
        textures[slot] = SlotTexture(texture=reference, texture_file=str(path))
        bindings[slot] = reference
        items.append(Texture(path, block.images[slot]))
    if particle_slot is not None or block.template == "cube":
        bindings["particle"] = f"#{particle}"
    items.append(Definition(model_file, {"parent": parent, "textures": bindings}))
    items.append(Definition(state_file, {"variants": {"": {"model": model}}}))

    publication = await deliver_static(block.filename, root, items, dry_run=dry_run, overwrite=overwrite)
    return BlockExportReceipt(
        **publication.model_dump(), filename=block.filename, template=block.template, face_size=block.size,
        block_id=resource.full_id, minecraft_version=version.version, resource_pack_format=version.resource_pack_format,
        parent=parent, model=model, model_file=str(model_file), blockstate_file=str(state_file),
        default_variant=model, textures=textures, faces=rule.faces, particle_slot=particle,
        diagnostics=block.diagnostics,
    )
