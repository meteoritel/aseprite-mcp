"""Build and verify GitHub Release assets: MCP wheel, standalone skill zip, Windows installer, and checksums."""

from __future__ import annotations

import argparse
import ast
from collections.abc import Sequence
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

_REQUIRED_WHEEL_MEMBERS = (
    "aseprite_mcp/instructions.md",
    "aseprite_mcp/lua_runtime/run.lua",
    "aseprite_mcp/lua_runtime/preflight.lua",
    "aseprite_mcp/core/minecraft/versions.json",
)
_SKILL_ZIP_NAME = "aseprite-mcp-use-skill.zip"
_INSTALLER_NAME = "install-windows.ps1"
_CHANGELOG_NAME = "CHANGELOG.md"
_IGNORED_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db"}
_IGNORED_SUFFIXES = {".pyc", ".pyo"}
_FIXED_ZIP_DATE = (2020, 1, 1, 0, 0, 0)
_REFERENCE_DEF_RE = re.compile(r"^\[([^\]]+)\]:\s+\S+")


def read_package_version(repo_root: Path) -> str:
    """Extract `__version__` from `aseprite_mcp/__init__.py` without importing the package."""
    init_file = repo_root / "aseprite_mcp" / "__init__.py"
    tree = ast.parse(init_file.read_text(encoding="utf-8"), filename=str(init_file))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "__version__":
                    value = ast.literal_eval(node.value)
                    if isinstance(value, str) and value.strip():
                        return value.strip()
    raise RuntimeError(f"Could not find string __version__ in {init_file}")


def read_python_version(repo_root: Path) -> str:
    """Read the target Python version from `.python-version`."""
    version_file = repo_root / ".python-version"
    version = version_file.read_text(encoding="utf-8").strip()
    if not version:
        raise RuntimeError(f"Empty Python version file: {version_file}")
    return version


def validate_tag_version(expected_tag: str, version: str) -> None:
    """Ensure a release tag (`vX.Y.Z`) matches the package version."""
    expected = f"v{version}"
    if expected_tag != expected:
        raise ValueError(f"Release tag {expected_tag!r} does not match package version {version!r} (expected {expected!r})")


def extract_changelog_section(changelog_path: Path, version: str) -> str:
    """Extract the Markdown body for `version` from Keep a Changelog formatted `CHANGELOG.md`."""
    lines = changelog_path.read_text(encoding="utf-8").splitlines()
    escaped = re.escape(version)
    header_re = re.compile(rf"^##\s+(?:\[v?{escaped}\]|v?{escaped})(?:\s+-\s+.*)?\s*$")

    reference_defs: dict[str, str] = {}
    for line in lines:
        match = _REFERENCE_DEF_RE.match(line)
        if match:
            reference_defs[match.group(1)] = line

    section_lines: list[str] | None = None
    for line in lines:
        if section_lines is None:
            if header_re.match(line):
                section_lines = []
            continue
        if line.startswith("## ") or _REFERENCE_DEF_RE.match(line):
            break
        section_lines.append(line)

    if section_lines is None:
        raise ValueError(f"Version {version!r} section not found in {changelog_path}")

    body = "\n".join(section_lines).strip()
    if not body:
        raise ValueError(f"Version {version!r} section in {changelog_path} is empty")

    used_refs = [
        ref_line for label, ref_line in reference_defs.items()
        if f"[{label}]" in body
    ]
    if used_refs:
        body = f"{body}\n\n" + "\n".join(used_refs)
    return body + "\n"


def _replace_ps_param_default(script_text: str, param_name: str, new_value: str) -> str:
    pattern = re.compile(rf'(\[string\]\${re.escape(param_name)}\s*=\s*)"[^"]*"')
    updated, count = pattern.subn(rf'\1"{new_value}"', script_text)
    if count != 1:
        raise RuntimeError(f"Expected exactly one default assignment for ${param_name} in installer script, found {count}")
    return updated


def render_installer_script(
    installer_src: Path,
    installer_dst: Path,
    *,
    python_version: str,
    tag: str | None = None,
    repo: str | None = None,
) -> Path:
    """Copy `install-windows.ps1` with release defaults injected from single sources of truth."""
    text = installer_src.read_text(encoding="utf-8")
    text = _replace_ps_param_default(text, "PythonVersion", python_version)
    if tag is not None:
        text = _replace_ps_param_default(text, "Tag", tag)
    if repo is not None:
        text = _replace_ps_param_default(text, "Repo", repo)
    installer_dst.write_text(text, encoding="utf-8", newline="\n")
    return installer_dst


def verify_wheel_contents(wheel_path: Path) -> None:
    """Verify the built wheel contains all runtime non-Python assets."""
    with zipfile.ZipFile(wheel_path, "r") as archive:
        members = set(archive.namelist())
    missing = [member for member in _REQUIRED_WHEEL_MEMBERS if member not in members]
    if missing:
        raise RuntimeError(f"Wheel {wheel_path.name} is missing required packaged assets: {', '.join(missing)}")


def _is_ignored(rel_path: Path) -> bool:
    if any(part in _IGNORED_NAMES for part in rel_path.parts):
        return True
    return rel_path.suffix.lower() in _IGNORED_SUFFIXES


def package_skill_zip(skill_dir: Path, output_zip: Path) -> Path:
    """Pack `skills/aseprite-mcp-use` into a standalone zip with a top-level folder."""
    skill_dir = skill_dir.resolve()
    if not (skill_dir / "SKILL.md").is_file():
        raise FileNotFoundError(f"Skill entry file not found: {skill_dir / 'SKILL.md'}")

    output_zip.parent.mkdir(parents=True, exist_ok=True)
    files = sorted(
        path for path in skill_dir.rglob("*")
        if path.is_file() and not _is_ignored(path.relative_to(skill_dir))
    )
    prefix = skill_dir.name
    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for file_path in files:
            rel_posix = file_path.relative_to(skill_dir).as_posix()
            info = zipfile.ZipInfo(filename=f"{prefix}/{rel_posix}", date_time=_FIXED_ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, file_path.read_bytes())

    with zipfile.ZipFile(output_zip, "r") as archive:
        members = set(archive.namelist())
    expected_entry = f"{prefix}/SKILL.md"
    if expected_entry not in members:
        raise RuntimeError(f"Skill archive {output_zip.name} is missing {expected_entry}")
    return output_zip


def write_sha256_sums(files: Sequence[Path], output_file: Path) -> Path:
    """Write deterministic SHA-256 checksums for release assets."""
    lines: list[str] = []
    for path in sorted(files, key=lambda item: item.name):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.name}")
    output_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_file


def build_release_assets(
    repo_root: Path,
    out_dir: Path,
    *,
    expected_tag: str | None = None,
    repo: str | None = None,
    notes_out: Path | None = None,
) -> list[Path]:
    """Build wheel, standalone skill zip, Windows installer copy, and SHA256SUMS."""
    repo_root = repo_root.resolve()
    out_dir = out_dir.resolve()
    version = read_package_version(repo_root)
    python_version = read_python_version(repo_root)
    if expected_tag is not None:
        validate_tag_version(expected_tag, version)

    if notes_out is not None:
        notes_path = notes_out.resolve()
        if notes_path.is_relative_to(out_dir):
            raise ValueError(f"--notes-out ({notes_path}) must be outside --out-dir ({out_dir})")
        notes_text = extract_changelog_section(repo_root / _CHANGELOG_NAME, version)
        notes_path.parent.mkdir(parents=True, exist_ok=True)
        notes_path.write_text(notes_text, encoding="utf-8")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(out_dir)],
        cwd=repo_root,
        check=True,
    )
    wheels = sorted(out_dir.glob("aseprite_mcp-*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"Expected exactly one built wheel in {out_dir}, found: {[w.name for w in wheels]}")
    wheel_path = wheels[0]
    expected_prefix = f"aseprite_mcp-{version}-"
    if not wheel_path.name.startswith(expected_prefix):
        raise RuntimeError(f"Built wheel {wheel_path.name!r} does not match expected prefix {expected_prefix!r}")
    verify_wheel_contents(wheel_path)

    skill_zip = package_skill_zip(repo_root / "skills" / "aseprite-mcp-use", out_dir / _SKILL_ZIP_NAME)

    installer_src = repo_root / "scripts" / _INSTALLER_NAME
    if not installer_src.is_file():
        raise FileNotFoundError(f"Installer script not found: {installer_src}")
    installer_dst = render_installer_script(
        installer_src,
        out_dir / _INSTALLER_NAME,
        python_version=python_version,
        tag=expected_tag,
        repo=repo,
    )

    assets = [wheel_path, skill_zip, installer_dst]
    checksums = write_sha256_sums(assets, out_dir / "SHA256SUMS.txt")
    return [*assets, checksums]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build and verify GitHub Release assets for Aseprite MCP.")
    parser.add_argument("--out-dir", type=Path, default=Path("dist/release"), help="Output directory for release assets.")
    parser.add_argument("--expected-tag", default=None, help="Optional release tag (e.g. v0.1.0) to validate against __version__.")
    parser.add_argument("--repo", default=None, help="Optional GitHub repository slug (owner/name) injected into install-windows.ps1.")
    parser.add_argument("--notes-out", type=Path, default=None, help="Optional output file path for the extracted CHANGELOG.md release notes.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    repo_root = Path(__file__).resolve().parents[1]
    assets = build_release_assets(
        repo_root,
        args.out_dir,
        expected_tag=args.expected_tag,
        repo=args.repo,
        notes_out=args.notes_out,
    )
    for asset in assets:
        print(asset)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
