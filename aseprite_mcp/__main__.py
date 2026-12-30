"""CLI entry point for the Aseprite MCP server and environment self-check."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import import_module
import os
from pathlib import Path
import sys
import tempfile

from mcp.server.mcpserver.exceptions import ToolError

from . import __version__, create_server
from .core.commands import env_var_source
from .core.instructions import load_instructions
from .core.preflight import probe_aseprite
from .core.state import (
    LEGACY_WORKSPACE_ENV_VAR,
    WORKSPACE_ENV_VAR,
    get_configured_workspace_dir,
)

_REQUIRED_MODULES = ("anyio", "dotenv", "fontTools", "mcp", "PIL", "pydantic")


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


def _check_python() -> CheckResult:
    version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    ok = sys.version_info >= (3, 13)
    detail = f"{version} ({sys.executable})" if ok else f"{version} (Python >= 3.13 required; use uv)"
    return CheckResult("python", ok, detail)


def _check_dependencies() -> CheckResult:
    missing: list[str] = []
    for module_name in _REQUIRED_MODULES:
        try:
            import_module(module_name)
        except Exception as exc:
            missing.append(f"{module_name} ({exc})")
    if missing:
        return CheckResult("dependencies", False, f"import failed: {', '.join(missing)}")
    return CheckResult("dependencies", True, ", ".join(_REQUIRED_MODULES))


def _check_package_assets() -> CheckResult:
    package_root = Path(__file__).resolve().parent
    try:
        load_instructions(package_root / "instructions.md")
    except RuntimeError as exc:
        return CheckResult("assets", False, str(exc))

    required = (
        package_root / "lua_runtime" / "run.lua",
        package_root / "lua_runtime" / "preflight.lua",
        package_root / "core" / "minecraft" / "versions.json",
    )
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        return CheckResult("assets", False, f"missing packaged assets: {', '.join(missing)}")
    return CheckResult("assets", True, f"instructions, lua_runtime, versions.json ({package_root})")


def _check_aseprite() -> CheckResult:
    try:
        editor = probe_aseprite()
    except ToolError as exc:
        return CheckResult("aseprite", False, str(exc))
    return CheckResult(
        "aseprite", True,
        f"{editor.version} - {editor.executable} ({editor.source}); script parameters, JSON, pixel read/write OK",
    )


def _check_workspace() -> CheckResult:
    try:
        configured = get_configured_workspace_dir()
    except ToolError as exc:
        return CheckResult("workspace", False, str(exc))

    if configured is not None:
        if os.getenv(WORKSPACE_ENV_VAR) and os.getenv(WORKSPACE_ENV_VAR, "").strip():
            var_name = WORKSPACE_ENV_VAR
        else:
            var_name = LEGACY_WORKSPACE_ENV_VAR
        source = f"{var_name} ({env_var_source(var_name) or 'env'})"
        target = Path(configured)
    else:
        source = "cwd (ASEPRITE_MCP_WORKSPACE unset; pass absolute paths or configure workspace)"
        target = Path(os.getcwd())

    if not target.is_dir():
        return CheckResult("workspace", False, f"directory does not exist: {target} [{source}]")

    try:
        with tempfile.TemporaryFile(dir=target):
            pass
    except OSError as exc:
        return CheckResult("workspace", False, f"directory is not writable: {target} ({exc}) [{source}]")

    return CheckResult("workspace", True, f"{target} (writable) [{source}]")


def run_environment_check() -> list[CheckResult]:
    """Run lightweight local deployment checks without starting the MCP server."""
    return [
        _check_python(),
        _check_dependencies(),
        _check_package_assets(),
        _check_aseprite(),
        _check_workspace(),
    ]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aseprite-mcp",
        description="Aseprite MCP stdio server (default) and environment checker.",
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("check", help="Verify Python, dependencies, packaged assets, Aseprite, and workspace.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "check":
        results = run_environment_check()
        for item in results:
            status = "OK" if item.ok else "FAIL"
            print(f"[{status}] {item.name}: {item.detail}")
        return 0 if all(item.ok for item in results) else 1

    create_server().run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
