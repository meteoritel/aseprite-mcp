import asyncio
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from weakref import WeakKeyDictionary
import dotenv

from anyio import CancelScope
from mcp.server.mcpserver.exceptions import ToolError

ASEPRITE_PATH_ENV_VAR = "ASEPRITE_PATH"


def _repo_dotenv_path(package_root: Path | None = None) -> Path | None:
    """Return the repository root `.env` path only when running from a source checkout."""
    root = (package_root or Path(__file__).resolve().parents[2]).resolve()
    if (root / "pyproject.toml").is_file() and (root / "aseprite_mcp" / "__init__.py").is_file():
        return root / ".env"
    return None


def _load_repo_dotenv(path: Path | None) -> dict[str, str]:
    if path is None or not path.is_file():
        return {}
    before = set(os.environ)
    dotenv.load_dotenv(dotenv_path=path)
    return {key: os.environ[key] for key in set(os.environ) - before}


_DOTENV_LOADED = _load_repo_dotenv(_repo_dotenv_path())


def env_var_source(var_name: str) -> str | None:
    """Return where a non-blank environment variable came from: '.env', 'env', or None."""
    value = os.getenv(var_name)
    if value is None or not value.strip():
        return None
    if _DOTENV_LOADED.get(var_name) == value:
        return ".env"
    return "env"


def validate_env_path(var_name: str, value: str) -> str:
    """Fail fast when an environment path contains ASCII control characters (e.g. .env \\a escape)."""
    if any(ord(ch) < 32 for ch in value):
        raise ToolError(
            f"Invalid {var_name} containing control characters ({value!r}). "
            "In .env on Windows, do not wrap backslash paths in double quotes; "
            "remove quotes or use forward slashes (e.g. C:/Program Files/Aseprite/aseprite.exe)."
        )
    return value


def _steam_library_roots(steam_dir: Path) -> list[Path]:
    roots = [steam_dir]
    vdf_path = steam_dir / "steamapps" / "libraryfolders.vdf"
    try:
        content = vdf_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return roots
    for raw in re.findall(r'"path"\s+"([^"]+)"', content):
        candidate = Path(raw.replace("\\\\", "\\"))
        if candidate not in roots:
            roots.append(candidate)
    return roots


def _standard_aseprite_paths() -> list[Path]:
    """Return common platform install paths for Aseprite when ASEPRITE_PATH is unset."""
    candidates: list[Path] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            candidates.append(path)

    if os.name == "nt":
        for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.getenv(env_key)
            if not base:
                continue
            root = Path(base)
            add(root / "Aseprite" / "Aseprite.exe")
            for library in _steam_library_roots(root / "Steam"):
                add(library / "steamapps" / "common" / "Aseprite" / "Aseprite.exe")
        local_app_data = os.getenv("LOCALAPPDATA")
        if local_app_data:
            add(Path(local_app_data) / "Programs" / "Aseprite" / "Aseprite.exe")
        add(Path.home() / "scoop" / "apps" / "aseprite" / "current" / "Aseprite.exe")
    elif sys.platform == "darwin":
        add(Path("/Applications/Aseprite.app/Contents/MacOS/aseprite"))
        add(Path.home() / "Applications/Aseprite.app/Contents/MacOS/aseprite")
        add(
            Path.home()
            / "Library/Application Support/Steam/steamapps/common/Aseprite/Aseprite.app/Contents/MacOS/aseprite"
        )
    else:
        for steam_root in (Path.home() / ".local/share/Steam", Path.home() / ".steam/steam"):
            for library in _steam_library_roots(steam_root):
                add(library / "steamapps/common/Aseprite/aseprite")

    return candidates


@dataclass(frozen=True, slots=True)
class AsepriteLocation:
    executable: str | None
    source: str
    configured: str | None = None

    def require_executable(self) -> str:
        if self.executable is not None:
            return self.executable
        if self.configured is not None:
            raise ToolError(
                f"{ASEPRITE_PATH_ENV_VAR}={self.configured!r} (from {self.source}) was not found. "
                "Verify the path in your MCP client config or repo .env."
            )
        raise ToolError(
            "executable not found in PATH or standard install locations. "
            "Set ASEPRITE_PATH in your MCP client config or repo .env, or add Aseprite to PATH."
        )


def resolve_aseprite_executable(configured: str | None = None) -> AsepriteLocation:
    """Resolve Aseprite executable: explicit arg/env/.env > PATH > standard install paths."""
    if configured is not None:
        raw = configured.strip()
        source = "arg"
        if not raw:
            return AsepriteLocation(executable=None, source=source, configured=configured)
    else:
        env_value = os.getenv(ASEPRITE_PATH_ENV_VAR)
        if env_value is not None and env_value.strip():
            raw = env_value.strip()
            source = env_var_source(ASEPRITE_PATH_ENV_VAR) or "env"
        else:
            raw = None
            source = "missing"

    if raw is not None:
        validate_env_path(f"{ASEPRITE_PATH_ENV_VAR} (from {source})", raw)
        expanded = os.path.expanduser(raw)
        resolved = shutil.which(expanded)
        if resolved is None:
            path = Path(expanded)
            if path.is_dir():
                raise ToolError(
                    f"{ASEPRITE_PATH_ENV_VAR} points to a directory ({expanded!r}, from {source}); "
                    "specify the Aseprite executable file instead."
                )
            if path.is_file():
                resolved = str(path)
        return AsepriteLocation(executable=resolved, source=source, configured=raw)

    from_path = shutil.which("aseprite")
    if from_path:
        return AsepriteLocation(executable=from_path, source="PATH")

    for candidate in _standard_aseprite_paths():
        if candidate.is_file():
            return AsepriteLocation(executable=str(candidate), source="auto")

    return AsepriteLocation(executable=None, source="missing")


def reject_traversal(path: str) -> str | None:
    """Reject parent-directory traversal in a user-supplied path.

    Returns an error message string when the path contains a `..`
    component, or None when the path looks safe.

    The check runs on the RAW path split into components on both
    separators — normalizing first would let os.path.normpath collapse an
    embedded `..` and hide it. Filenames like `foo..bar.aseprite` (dots
    inside a component) are not false positives. Absolute paths and tilde
    expansion are not rejected here: this function targets traversal
    only, not access scoping.
    """
    components = [p for p in re.split(r"[\\/]+", path) if p not in ("", ".")]
    if ".." in components:
        return "Invalid filename: parent directory traversal not allowed"
    return None


PROCESS_TIMEOUT_SECONDS = 60
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
READ_CHUNK_BYTES = 64 * 1024
DEFAULT_MAX_CONCURRENCY = 4
MAX_CONCURRENCY_ENV_VAR = "ASEPRITE_MAX_CONCURRENCY"


class AsepriteProcessError(ToolError):
    def __init__(self, message: str, stdout: str):
        super().__init__(message)
        self.stdout = stdout

_PROCESS_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, tuple[int, asyncio.Semaphore]] = WeakKeyDictionary()


def _max_concurrency() -> int:
    raw = os.getenv(MAX_CONCURRENCY_ENV_VAR)
    if not raw:
        return DEFAULT_MAX_CONCURRENCY
    try:
        limit = int(raw)
    except ValueError:
        return DEFAULT_MAX_CONCURRENCY
    return max(1, min(limit, 32))


def _process_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    limit = _max_concurrency()
    cached = _PROCESS_SEMAPHORES.get(loop)
    if cached is None or cached[0] != limit:
        semaphore = asyncio.Semaphore(limit)
        _PROCESS_SEMAPHORES[loop] = (limit, semaphore)
        return semaphore
    return cached[1]


async def _terminate_process(process: asyncio.subprocess.Process) -> None:
    if os.name == "nt":
        if process.returncode is None:
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/PID", str(process.pid), "/T", "/F",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            await killer.wait()
            if process.returncode is None:
                process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    await process.wait()


class AsepriteCommand:
    """Execute one owned Aseprite batch process with bounded resources."""

    @staticmethod
    async def run_command(args: list[str]) -> str:
        async with _process_semaphore():
            return await AsepriteCommand._run_command_unbounded(args)

    @staticmethod
    async def _run_command_unbounded(args: list[str]) -> str:
        try:
            executable = resolve_aseprite_executable().require_executable()
        except ToolError as exc:
            raise ToolError(f"Could not start Aseprite: {exc}") from exc
        cmd = [executable, *args]
        options = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
                   if os.name == "nt" else {"start_new_session": True})
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd, stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **options,
            )
        except OSError as exc:
            raise ToolError(f"Could not start Aseprite: {exc}") from exc

        stdout, stderr = bytearray(), bytearray()
        output_size = 0

        async def read_stream(stream, destination):
            nonlocal output_size
            while chunk := await stream.read(READ_CHUNK_BYTES):
                output_size += len(chunk)
                if output_size > MAX_OUTPUT_BYTES:
                    raise ToolError(f"Aseprite output exceeded {MAX_OUTPUT_BYTES} bytes; read a smaller region or print less data")
                destination.extend(chunk)

        tasks = [asyncio.create_task(read_stream(process.stdout, stdout)),
                 asyncio.create_task(read_stream(process.stderr, stderr)),
                 asyncio.create_task(process.wait())]
        try:
            async with asyncio.timeout(PROCESS_TIMEOUT_SECONDS):
                await asyncio.gather(*tasks)
        except BaseException as exc:
            # SDK cancellation uses an AnyIO scope; cleanup must finish before
            # that scope can cancel the next subprocess wait as well.
            with CancelScope(shield=True):
                await _terminate_process(process)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            if isinstance(exc, TimeoutError):
                raise AsepriteProcessError(
                    f"Aseprite timed out after {PROCESS_TIMEOUT_SECONDS} seconds",
                    stdout.decode("utf-8", errors="replace"),
                ) from exc
            raise

        output = stdout.decode("utf-8", errors="replace")
        diagnostic = stderr.decode("utf-8", errors="replace")
        if process.returncode:
            detail = "\n".join(part.strip() for part in (output, diagnostic) if part.strip())
            raise AsepriteProcessError(f"Aseprite exited with code {process.returncode}: {detail}", output)
        return output

    @staticmethod
    async def execute_user_script(script_content: str, filename: str | None = None) -> str:
        try:
            with tempfile.NamedTemporaryFile(suffix=".lua", delete=False, mode="w", encoding="utf-8") as script:
                script.write(script_content)
                script_path = script.name
            try:
                args = ["--batch"]
                if filename is not None:
                    args.append(filename)
                args.extend(["--script", script_path])
                return await AsepriteCommand.run_command(args)
            finally:
                os.unlink(script_path)
        except OSError as exc:
            raise ToolError(f"Could not prepare Aseprite script: {exc}") from exc
