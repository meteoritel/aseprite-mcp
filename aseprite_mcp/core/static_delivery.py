"""Compare and publish textures and their optional JSON definitions."""

from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from .concurrency import reserve_artifacts
from .contracts import ContractModel
from .file_publication import FileReplacement, publish_files, require_distinct_paths
from .png_encoding import PngEncoding, apply_png_encoding, require_indexable

TextureOverwrite = Literal["none", "textures"]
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
    png_encoding: PngEncoding
    changes: list[FileChange]
    files: list[str]

    def summary(self) -> str:
        conflicts = sum(change.status == "conflict" for change in self.changes)
        if self.dry_run:
            return f"Previewed {len(self.changes)} target(s), {conflicts} conflict(s), no files written"
        note = f" (png_encoding={self.png_encoding})" if self.png_encoding != "default" else ""
        return f"Published {len(self.files)} changed file(s){note}"


def check_static_sidecar(sidecar: Path) -> None:
    advice = "Repair the sidecar or choose a different target."
    try:
        content = sidecar.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        if not sidecar.is_symlink():
            return
        raise ToolError(f"Could not read existing metadata '{sidecar}'. {advice}") from exc
    except (OSError, UnicodeError) as exc:
        raise ToolError(f"Could not read existing metadata '{sidecar}': {exc}. {advice}") from exc
    try:
        metadata = json.loads(content)
    except ValueError as exc:
        raise ToolError(f"Invalid JSON metadata in '{sidecar}': {exc}. {advice}") from exc
    if not isinstance(metadata, dict):
        raise ToolError(f"Expected a JSON object in '{sidecar}'. {advice}")
    if "animation" in metadata:
        raise ToolError(f"Static PNG conflicts with existing animation metadata in '{sidecar}'. {advice}")


def _same_contents(item: Texture | Definition, encoding: PngEncoding) -> bool:
    if isinstance(item, Definition):
        return json.loads(item.target.read_text(encoding="utf-8-sig")) == item.document
    with Image.open(item.target) as existing:
        if existing.format != "PNG" or existing.n_frames != 1 or existing.size != item.image.size:
            return False
        expected = item.image.convert("RGBA")
        if existing.mode == "P" and encoding != "default":
            # Indexed output maps every fully transparent source color to transparent black.
            transparent = expected.getchannel("A").point([255] + [0] * 255)
            expected.paste((0, 0, 0, 0), mask=transparent)
        return existing.convert("RGBA").tobytes() == expected.tobytes()


def _compare(
    item: Texture | Definition, overwrite: Overwrite, destinations: set[Path], encoding: PngEncoding,
) -> FileChange:
    path = item.target
    exists = path.exists()

    def conflict(reason: str) -> FileChange:
        return FileChange(path=str(path), exists=exists, status="conflict", reason=reason)

    if any(parent.exists() and not parent.is_dir() for parent in path.parents):
        return conflict("A parent path is a file")
    if path.is_symlink() or (exists and not path.is_file()):
        return conflict("Expected a regular target file")
    sidecar = Path(str(path) + ".mcmeta")
    if isinstance(item, Texture) and sidecar not in destinations:
        try:
            check_static_sidecar(sidecar)
        except ToolError as exc:
            return conflict(str(exc))
    if not exists:
        return FileChange(path=str(path), exists=False, status="created", reason="New file")
    try:
        same = _same_contents(item, encoding)
    except (ValueError, OSError, Image.DecompressionBombError) as exc:
        return conflict(f"Cannot compare existing file: {exc}")
    if same:
        return FileChange(path=str(path), exists=True, status="unchanged", reason="Same content")
    if isinstance(item, Definition) and overwrite != "all":
        return conflict("Existing JSON differs. Review it before using overwrite='all'.")
    if overwrite == "none":
        return conflict("Existing pixels differ. Use overwrite='textures' to update the PNG.")
    reason = "Replace existing JSON definition" if isinstance(item, Definition) else "Update pixels"
    return FileChange(path=str(path), exists=True, status="modified", reason=reason)


async def deliver_static(
    source: str, root: Path, items: list[Texture | Definition], *, dry_run: bool, overwrite: Overwrite,
    png_encoding: PngEncoding = "default",
) -> Publication:
    targets = [item.target for item in items]
    require_distinct_paths([Path(source), *targets])
    destinations = set(targets)
    resolved_root = root.resolve()
    for path in targets:
        if not path.resolve().is_relative_to(resolved_root) or any(p in destinations for p in path.parents):
            raise ToolError(f"Invalid destination under output_directory: {path}")

    await reserve_artifacts(targets, read_only=dry_run, sidecars=True)
    changes = [_compare(item, overwrite, destinations, png_encoding) for item in items]
    receipt = Publication(dry_run=dry_run, overwrite=overwrite, png_encoding=png_encoding, changes=changes, files=[])
    conflicts = [f"{c.path}: {c.reason}" for c in changes if c.status == "conflict"]
    if conflicts and not dry_run:
        raise ToolError("No files written. " + "\n".join(conflicts))

    pending = []
    for item, change in zip(items, changes, strict=True):
        if dry_run or change.status == "unchanged":
            if png_encoding == "indexed" and isinstance(item, Texture):
                require_indexable(item.image)
        else:
            pending.append(item)

    if pending:
        _publish_changes(pending, png_encoding)
        receipt.files = [str(item.target) for item in pending]
    return receipt


def _publish_changes(items: list[Texture | Definition], encoding: PngEncoding) -> None:
    try:
        with tempfile.TemporaryDirectory(prefix="aseprite-static-") as work:
            staged = []
            for index, item in enumerate(items):
                output = Path(work) / f"{index}{item.target.suffix}"
                if isinstance(item, Texture):
                    item.image.save(output, format="PNG")
                    if encoding != "default":
                        apply_png_encoding(output, encoding)
                    with Image.open(output) as png:
                        if png.size != item.image.size:
                            raise ToolError(f"Invalid staged dimensions for {item.target}")
                        png.verify()
                else:
                    output.write_text(json.dumps(item.document, indent=2) + "\n", encoding="utf-8")
                staged.append(FileReplacement(output, item.target))
            publish_files(staged)
    except OSError as exc:
        raise ToolError(f"Could not stage export: {exc}") from exc
