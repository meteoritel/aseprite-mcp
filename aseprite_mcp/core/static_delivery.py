"""Compare and publish static textures and their optional Minecraft resource definitions."""

from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from .concurrency import artifact_locks
from .contracts import ContractModel
from .file_publication import FileReplacement, publish_files, require_distinct_paths
from .minecraft_texture import check_static_sidecar

Overwrite = Literal["none", "textures", "all"]


@dataclass(frozen=True, slots=True)
class Texture:
    target: Path
    image: Image.Image


@dataclass(frozen=True, slots=True)
class Definition:
    target: Path
    document: dict[str, object]


class FileChange(ContractModel):
    path: str
    status: Literal["created", "unchanged", "modified", "conflict"]
    exists: bool
    reason: str


class Publication(ContractModel):
    dry_run: bool
    overwrite: Overwrite
    changes: list[FileChange]
    files: list[str]

    def summary(self) -> str:
        conflicts = sum(change.status == "conflict" for change in self.changes)
        if self.dry_run:
            return f"Previewed {len(self.changes)} target(s), {conflicts} conflict(s), no files written"
        return f"Published {len(self.files)} changed file(s)"


def _same_contents(item: Texture | Definition) -> bool:
    if isinstance(item, Definition):
        return json.loads(item.target.read_text(encoding="utf-8-sig")) == item.document
    with Image.open(item.target) as existing:
        return (
            existing.format == "PNG" and existing.n_frames == 1
            and existing.size == item.image.size
            and existing.convert("RGBA").tobytes() == item.image.convert("RGBA").tobytes()
        )


def _compare(item: Texture | Definition, overwrite: Overwrite) -> FileChange:
    path = item.target
    exists = path.exists()

    def conflict(reason: str) -> FileChange:
        return FileChange(path=str(path), exists=exists, status="conflict", reason=reason)

    if any(parent.exists() and not parent.is_dir() for parent in path.parents):
        return conflict("A parent path is a file")
    if path.is_symlink() or (exists and not path.is_file()):
        return conflict("Expected a regular target file")
    if isinstance(item, Texture):
        try:
            check_static_sidecar(
                Path(str(path) + ".mcmeta"),
                advice="Repair the sidecar or select a different output filename or block_id.",
            )
        except ToolError as exc:
            return conflict(str(exc))
    if not exists:
        return FileChange(path=str(path), exists=False, status="created", reason="New file")
    try:
        same = _same_contents(item)
    except (ValueError, OSError, Image.DecompressionBombError) as exc:
        return conflict(f"Cannot compare existing file: {exc}")
    if same:
        return FileChange(path=str(path), exists=True, status="unchanged", reason="Same content")
    if isinstance(item, Definition) and overwrite != "all":
        return conflict("Existing JSON differs. Inspect the model or variants before authorizing overwrite='all'.")
    if overwrite == "none":
        return conflict("Existing pixels differ. Use overwrite='textures' to update the PNG.")
    reason = "Replace existing JSON definition" if isinstance(item, Definition) else "Update pixels"
    return FileChange(path=str(path), exists=True, status="modified", reason=reason)


async def deliver_static(
    source: str, root: Path, items: list[Texture | Definition], *, dry_run: bool, overwrite: Overwrite,
) -> Publication:
    targets = [item.target for item in items]
    require_distinct_paths([Path(source), *targets])
    destinations = set(targets)
    resolved_root = root.resolve()
    for path in targets:
        if not path.resolve().is_relative_to(resolved_root) or any(p in destinations for p in path.parents):
            raise ToolError(f"Invalid destination under output_directory: {path}")

    with tempfile.TemporaryDirectory(prefix="aseprite-static-") as work:
        staged = []
        for index, item in enumerate(items):
            output = Path(work) / f"{index}{item.target.suffix}"
            if isinstance(item, Texture):
                item.image.save(output, format="PNG")
                with Image.open(output) as png:
                    if png.size != item.image.size:
                        raise ToolError(f"Invalid staged dimensions for {item.target}")
                    png.verify()
            else:
                output.write_text(json.dumps(item.document, indent=2) + "\n", encoding="utf-8")
            staged.append(FileReplacement(output, item.target))

        async with artifact_locks(targets, read_only=dry_run, sidecars=True):
            changes = [_compare(item, overwrite) for item in items]
            receipt = Publication(dry_run=dry_run, overwrite=overwrite, changes=changes, files=[])
            if dry_run:
                return receipt
            conflicts = [f"{c.path}: {c.reason}" for c in changes if c.status == "conflict"]
            if conflicts:
                raise ToolError("No files written. " + "\n".join(conflicts))
            changed = [file for file, change in zip(staged, changes, strict=True) if change.status != "unchanged"]
            publish_files(changed)
            receipt.files = [str(file.target) for file in changed]
            return receipt
