"""Session-level active sprite tracking and filename resolution.

Each stdio session has one active file. Project tools can bind an explicit
path on resolution or after a successful operation. Calls that omit
`filename` use the active file captured before lock acquisition.

`prepare_filename()` is the single entry point every tool uses to turn the
user-supplied `filename` argument into a validated absolute path, so files
never silently land in the wrong directory.
"""

import os
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

from .commands import reject_traversal, validate_env_path
from .image_read import is_raster_image

_active_file: str | None = None
_request_active_file: ContextVar[str | None] = ContextVar("request_active_file")
_review_directory: tempfile.TemporaryDirectory | None = None

NO_ACTIVE_FILE_ERROR = (
    "no active project; call create_canvas (step 1) first, "
    "or pass an existing filename"
)

FILE_NOT_FOUND_HINT = (
    "not found; call create_canvas (step 1) first to create a project, "
    "or verify the file path"
)

WORKSPACE_ENV_VAR = "ASEPRITE_MCP_WORKSPACE"
LEGACY_WORKSPACE_ENV_VAR = "ASERITE_MCP_WORKSPACE"


def set_active_file(filename: str) -> None:
    """Anchor `filename` as the file subsequent no-filename calls operate on."""
    global _active_file
    _active_file = filename


def anchor_created_project(filename: str) -> str:
    """Anchor a newly created project and return an active-file notice."""
    previous = get_active_file()
    set_active_file(filename)
    if previous and os.path.normcase(previous) != os.path.normcase(filename):
        return f"active file switched from {previous}; pass explicit filename on every call when editing multiple files"
    return "anchored as active file for single-file calls; pass explicit filename for parallel multi-file workflows"


def get_active_file() -> str | None:
    """Return the active file selected for this request."""
    return _request_active_file.get(_active_file)


@contextmanager
def bind_active_file():
    """Keep implicit filenames stable while a request waits for its locks."""
    token = _request_active_file.set(get_active_file())
    try:
        yield
    finally:
        _request_active_file.reset(token)


def resolve_filename(filename: str) -> str | None:
    """Explicit filename wins; otherwise fall back to the active file.

    Returns None when no filename was given and none is anchored yet.
    Callers should anchor the resolved file via set_active_file() only
    after validating that it exists.
    """
    return filename or get_active_file()


def get_configured_workspace_dir() -> str | None:
    """Return explicitly configured workspace directory, if any.

    Checks `ASEPRITE_MCP_WORKSPACE` first and falls back to the legacy
    `ASERITE_MCP_WORKSPACE` spelling for backwards compatibility.
    """
    for var_name in (WORKSPACE_ENV_VAR, LEGACY_WORKSPACE_ENV_VAR):
        workspace = os.getenv(var_name)
        if workspace and workspace.strip():
            cleaned = validate_env_path(var_name, workspace.strip())
            return os.path.abspath(os.path.expanduser(cleaned))
    return None


def get_workspace_dir() -> str:
    """Directory that relative paths resolve against.

    Explicitly configured workspace (`ASEPRITE_MCP_WORKSPACE` / legacy
    `ASERITE_MCP_WORKSPACE`) wins; otherwise the server's current working directory.
    """
    return get_configured_workspace_dir() or os.getcwd()


def resolve_path(path: str) -> str:
    """Expand `~` and make a relative path absolute against the workspace."""
    expanded = os.path.expanduser(path)
    if not os.path.isabs(expanded):
        expanded = os.path.join(get_workspace_dir(), expanded)
    return os.path.abspath(expanded)


def prepare_filename(
    filename: str,
    *,
    must_exist: bool = True,
    anchor: bool = True,
) -> str:
    """Validate a tool's `filename` argument and return an absolute path.

    Steps: fall back to the active file when omitted, resolve relative
    paths against the workspace, reject `..` traversal, optionally require
    the file to exist, then anchor it as the active file.

    Set `anchor=False` for output paths (exports, copies) so writing a file
    never re-points the session's active file at it.

    Returns the absolute path; raises ToolError with a corrective hint on failure.
    """
    resolved = resolve_filename(filename)
    if resolved is None:
        raise ToolError(NO_ACTIVE_FILE_ERROR)

    # Check traversal on the RAW input: resolving first would let
    # os.path.abspath silently collapse `..` and hide the attack.
    traversal_error = reject_traversal(resolved)
    if traversal_error:
        raise ToolError(traversal_error)

    absolute = resolve_path(resolved)

    if must_exist and not os.path.exists(absolute):
        if is_raster_image(absolute):
            raise ToolError(
                f"Image file not found: {absolute}; verify the path or export from a project created with create_canvas (step 1)"
            )
        raise ToolError(f"Project file {absolute} {FILE_NOT_FOUND_HINT}")

    if anchor and filename:
        set_active_file(absolute)
    return absolute


def get_review_directory() -> str:
    """Temporary review images live until the owning stdio session exits."""
    global _review_directory
    if _review_directory is None:
        _review_directory = tempfile.TemporaryDirectory(prefix="aseprite-review-")
    return _review_directory.name


def preview_png_path(path: str) -> Path:
    """Apply the persisted preview suffix to an already resolved path."""
    resolved = Path(path)
    return resolved if resolved.suffix.lower() == ".png" else Path(str(resolved) + ".png")


def cleanup_review_directory() -> None:
    global _review_directory
    if _review_directory is not None:
        _review_directory.cleanup()
        _review_directory = None
