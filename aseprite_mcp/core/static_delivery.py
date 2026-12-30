"""Compare and publish textures and their optional JSON definitions."""

from collections.abc import Sequence
from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from .concurrency import Reservation
from .contracts import ContractModel
from .file_publication import (
    FileCondition, FileReplacement, check_paths, observe_target, publish_files, read_file, verify_files,
)
from .png_encoding import PngEncoding, apply_png_encoding, matches_png, require_indexable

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


def check_static_sidecar(sidecar: Path) -> FileCondition:
    advice = "Repair the sidecar or choose a different target."
    try:
        condition = observe_target(sidecar, "preserved .mcmeta")
        if condition.version is None:
            return condition
        version, raw = read_file(sidecar, condition.role)
        if version != condition:
            raise ToolError("Metadata changed while reading")
        content = raw.decode("utf-8")
    except (ToolError, UnicodeError) as exc:
        raise ToolError(f"Could not read existing metadata '{sidecar}': {exc}. {advice}") from exc
    try:
        metadata = json.loads(content)
    except ValueError as exc:
        raise ToolError(f"Invalid JSON metadata in '{sidecar}': {exc}. {advice}") from exc
    if not isinstance(metadata, dict):
        raise ToolError(f"Expected a JSON object in '{sidecar}'. {advice}")
    if "animation" in metadata:
        raise ToolError(f"Static PNG conflicts with existing animation metadata in '{sidecar}'. {advice}")
    return version


def _compare(
    item: Texture | Definition, target: FileCondition, overwrite: Overwrite, encoding: PngEncoding,
) -> FileChange:
    path = item.target
    exists = target.version is not None

    def conflict(reason: str) -> FileChange:
        return FileChange(path=str(path), exists=exists, status="conflict", reason=reason)

    if not exists:
        return FileChange(path=str(path), exists=False, status="created", reason="New file")
    compared, content = read_file(path, target.role)
    if compared != target:
        return conflict("Target changed since reservation; re-read before retrying.")
    try:
        if isinstance(item, Texture):
            same = matches_png(content, item.image, encoding)
        else:
            same = json.loads(content.decode("utf-8-sig")) == item.document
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


class StaticDelivery:
    """Bind publication to the exact ordered paths reserved before pixel sampling."""

    def __init__(
        self, locks: Reservation, root: Path, targets: list[Path], *, inputs: Sequence[FileCondition], dry_run: bool,
    ):
        resolved_root = root.resolve()
        for path in targets:
            if not path.resolve().is_relative_to(resolved_root):
                raise ToolError(f"Invalid destination under output_directory: {path}")

        destinations = set(targets)
        sidecars = {Path(str(path) + ".mcmeta") for path in targets if path.suffix.lower() == ".png"}
        self.preserved = sidecars - destinations
        if dry_run:
            locks.reserve(reads=[*targets, *self.preserved])
        else:
            locks.reserve(reads=self.preserved, writes=targets)
        self.targets = tuple(targets)
        self.dry_run = dry_run
        self.inputs = tuple(inputs)
        self.conditions = [
            observe_target(path, f"output_directory[{index}] {path.name}") for index, path in enumerate(targets)
        ]
        check_paths(self.inputs, self.conditions)

    def publish(
        self, contents: list[Image.Image | dict[str, object]], *, overwrite: Overwrite,
        png_encoding: PngEncoding = "default", extra_inputs: Sequence[FileCondition] = (),
    ) -> Publication:
        dependencies = list(dict.fromkeys((*self.inputs, *extra_inputs)))
        check_paths(dependencies, self.conditions)
        items = [
            Texture(path, content) if isinstance(content, Image.Image) else Definition(path, content)
            for path, content in zip(self.targets, contents, strict=True)
        ]
        changes = []
        for item, target in zip(items, self.conditions, strict=True):
            sidecar = Path(str(item.target) + ".mcmeta")
            if sidecar in self.preserved:
                try:
                    dependencies.append(check_static_sidecar(sidecar))
                except ToolError as exc:
                    changes.append(FileChange(
                        path=str(item.target), exists=target.version is not None, status="conflict", reason=str(exc),
                    ))
                    continue
            changes.append(_compare(item, target, overwrite, png_encoding))

        receipt = Publication(dry_run=self.dry_run, overwrite=overwrite, png_encoding=png_encoding, changes=changes, files=[])
        conflicts = [f"{c.path}: {c.reason}" for c in changes if c.status == "conflict"]
        if conflicts and not self.dry_run:
            raise ToolError("No files written. " + "\n".join(conflicts))

        pending = []
        for item, target, change in zip(items, self.conditions, changes, strict=True):
            if self.dry_run or change.status == "unchanged":
                if png_encoding == "indexed" and isinstance(item, Texture):
                    require_indexable(item.image)
                if change.status == "unchanged":
                    dependencies.append(target)
            else:
                pending.append((item, target))

        if pending:
            _publish_changes(pending, png_encoding, dependencies)
            receipt.files = [str(target.path) for _, target in pending]
        else:
            verify_files(dependencies)
        return receipt


def _publish_changes(
    items: list[tuple[Texture | Definition, FileCondition]], encoding: PngEncoding, inputs: Sequence[FileCondition],
) -> None:
    try:
        with tempfile.TemporaryDirectory(prefix="aseprite-static-") as work:
            staged = []
            for index, (item, target) in enumerate(items):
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
                staged.append(FileReplacement(output, target))
            publish_files(staged, inputs=inputs)
    except OSError as exc:
        raise ToolError(f"Could not stage export: {exc}") from exc
