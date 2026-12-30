"""Check the configured binary without opening a sprite or starting an MCP session."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from mcp.server.mcpserver.exceptions import ToolError

from .commands import resolve_aseprite_executable

_SCRIPT = Path(__file__).resolve().parents[1] / "lua_runtime" / "preflight.lua"
_TIMEOUT_SECONDS = 15


@dataclass(frozen=True, slots=True)
class VerifiedAseprite:
    executable: str
    source: str
    version: str


def _run(command: list[str], directory: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            command, cwd=directory, stdin=subprocess.DEVNULL, capture_output=True,
            encoding="utf-8", errors="replace", timeout=_TIMEOUT_SECONDS,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}),
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"inconclusive: {command[1]} timed out after {exc.timeout} seconds") from exc
    except OSError as exc:
        raise ToolError(f"launch failed: {exc}") from exc


def _check_version(process: subprocess.CompletedProcess[str]) -> str:
    output = (process.stdout + "\n" + process.stderr).strip()
    if process.returncode:
        raise ToolError(f"inconclusive: --version exited with code {process.returncode}: {output}")
    if not output:
        raise ToolError("inconclusive: no version output")

    line = output.splitlines()[0].strip()
    if line.split()[0] != "Aseprite":
        raise ToolError(f"wrong product: expected Aseprite, got {line}")
    version = re.match(r"Aseprite\s+([0-9]+)\.([0-9]+|x-dev)(?=[.\s+-]|$)", line)
    if not version:
        raise ToolError(f"inconclusive: unrecognized version {line}")

    major = int(version[1])
    minor = version[2]
    if major < 1 or (major == 1 and minor != "x-dev" and int(minor) < 3):
        raise ToolError(f"unsupported version: {line}; Aseprite 1.3 or newer required")
    return line


def _check_capabilities(process: subprocess.CompletedProcess[str]) -> None:
    missing = "aseprite-mcp: missing "
    for line in process.stdout.splitlines():
        if line.startswith(missing):
            raise ToolError(f"missing capability: {line.removeprefix(missing)}")
        if line == "aseprite-mcp: ok" and process.returncode == 0:
            return

    detail = (process.stdout + "\n" + process.stderr).strip()
    raise ToolError(f"inconclusive: no successful batch receipt (exit {process.returncode}): {detail}")


def probe_aseprite(configured: str | None = None) -> VerifiedAseprite:
    try:
        location = resolve_aseprite_executable(configured)
        # Resolve relative selections before switching both subprocesses to an empty directory.
        executable = os.path.abspath(location.require_executable())
    except ToolError as exc:
        raise ToolError(f"launch failed: {exc}") from exc

    target = f"{executable} ({location.source})"
    try:
        with TemporaryDirectory() as directory:
            version = _check_version(_run([executable, "--version"], directory))
            batch = [executable, "--batch", "--script-param", "probe=aseprite-mcp", "--script", str(_SCRIPT)]
            _check_capabilities(_run(batch, directory))
    except ToolError as exc:
        raise ToolError(f"{target}: {exc}") from exc
    except OSError as exc:
        raise ToolError(f"{target}: inconclusive: temporary directory error: {exc}") from exc
    return VerifiedAseprite(executable, location.source, version)
