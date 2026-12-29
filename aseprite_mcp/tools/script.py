from asyncio import to_thread
from hashlib import file_digest

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError

from ..core.commands import AsepriteCommand
from ..core.contracts import NextStep, NonEmptyStr, ToolOutput
from ..core.editing import execute_managed_script, native_project_path
from ..core.frame_review import (
    EditReview, EditReviewOutcome, EditReviewResult, ReviewWarning, WriteStatus,
    inline_review_steps, prepare_edit_review, review_after_write,
)
from ..core.results import ScriptOutput
from ..core.session import Session
from ..core.state import get_active_file, prepare_filename
from ..core.workflow import next_step, safe_next


class ReviewedScriptOutput(ScriptOutput, EditReviewResult):
    filename: str


def _script_next(target: str | None) -> list[NextStep]:
    if not target:
        return []
    return [next_step(
        "get_sprite_info",
        when="identify frames and layers after running the script",
        args={"filename": target},
    )]


def _project_digest(filename: str) -> bytes:
    with open(filename, "rb") as project:
        return file_digest(project, "sha256").digest()


async def run_lua_script(
    script: NonEmptyStr,
    filename: str = "",
    *,
    auto_save: bool = False,
    review: EditReview | None = None,
    ctx: Context[Session] | None = None,
) -> ToolOutput[ScriptOutput | ReviewedScriptOutput]:
    """Execute Aseprite Lua in batch mode when no dedicated MCP tool fits (check `search_tools` first).

    API reference: https://www.aseprite.org/api/.
    - `filename` opens as `app.activeSprite`.
    - Default: script saves via `spr:saveAs(spr.filename)`. `auto_save=True` runs on a working copy and publishes it on success.
    - Lua 5.4: use `x^y` and `math.atan(y, x)`. `newCel` copies its Image argument (fill first or draw on `cel.image`).
    - Cel image coordinates are cel-local (offset by `cel.position`). Use `print()` for stdout.

    WARNING: unrestricted host code (including io/os). Only run trusted scripts.

    Args:
        script: Lua source code.
        filename: Project to open (defaults to active file).
        auto_save: Publish the working copy on success (native project required).
        review: Optional inline review after execution (native project required).
    """
    if not script.strip():
        raise ToolError("Script cannot be empty")
    if auto_save or review is not None:
        target = native_project_path(prepare_filename(filename))
    else:
        target = prepare_filename(filename) if filename else get_active_file()

    cache = ctx.request_context.lifespan_context.snapshots if ctx is not None else None
    prepared_review = prepare_edit_review(target, review, cache) if review is not None else None
    summary = "Run lua script completed"

    if auto_save:
        execution = await execute_managed_script(script, target, review=prepared_review)
        if execution.inline_review is None:
            return ToolOutput(summary=summary, data=ScriptOutput(stdout=execution.stdout), next=safe_next(_script_next, target))
        assert review is not None
        return _reviewed_output(target, summary, execution.stdout, execution.inline_review, review)

    if prepared_review is None:
        try:
            stdout = await AsepriteCommand.execute_user_script(script, target)
        except ToolError as exc:
            if target is None:
                raise ToolError(f"{exc}; no active project — call create_canvas (step 1) first or pass filename") from exc
            raise
        return ToolOutput(summary=summary, data=ScriptOutput(stdout=stdout), next=safe_next(_script_next, target))

    before = await to_thread(_project_digest, target)
    stdout = await AsepriteCommand.execute_user_script(script, target)
    try:
        after = await to_thread(_project_digest, target)
    except OSError:
        status: WriteStatus = "unavailable"
    else:
        status = "unchanged" if before == after else "changed_on_disk"

    outcome = await review_after_write(prepared_review, status)
    if status == "unchanged":
        outcome.warnings.append(ReviewWarning(
            code="unchanged_on_disk", message="The target file has identical contents after execution. Check the script's save call if you expected an edit.",
        ))
    assert review is not None
    return _reviewed_output(target, summary, stdout, outcome, review)


def _reviewed_output(
    target: str,
    summary: str,
    stdout: str,
    outcome: EditReviewOutcome,
    requested_review: EditReview,
) -> ToolOutput[ReviewedScriptOutput]:
    reviewed_data = ReviewedScriptOutput(
        filename=target,
        stdout=stdout,
        write_status=outcome.write_status,
        review=outcome.review,
        warnings=outcome.warnings,
    )
    return ToolOutput(
        summary=summary,
        data=reviewed_data,
        next=safe_next(inline_review_steps, outcome.review, requested_review, target),
        pngs=outcome.images,
    )
