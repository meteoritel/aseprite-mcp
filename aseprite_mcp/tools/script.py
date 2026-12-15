from asyncio import to_thread
from hashlib import file_digest
from typing import Annotated

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult

from ..core.commands import AsepriteCommand
from ..core.contracts import NonEmptyStr, ToolOutput, image_tool_result
from ..core.editing import execute_managed_script, native_project_path
from ..core.frame_review import EditReview, EditReviewResult, ReviewWarning, WriteStatus, edit_and_sample, prepare_edit_review, review_after_write
from ..core.results import ScriptOutput
from ..core.review_snapshots import ReviewSnapshots
from ..core.state import get_active_file, prepare_filename
from ..core.workflow import build_next_steps


class ReviewedScriptOutput(ScriptOutput, EditReviewResult):
    filename: str


def _project_digest(filename: str) -> bytes:
    with open(filename, "rb") as project:
        return file_digest(project, "sha256").digest()


async def run_lua_script(
    script: NonEmptyStr,
    filename: str = "",
    *,
    auto_save: bool = False,
    review: EditReview | None = None,
    ctx: Context[ReviewSnapshots] | None = None,
) -> Annotated[CallToolResult, ToolOutput[ScriptOutput | ReviewedScriptOutput]]:
    """Execute arbitrary Aseprite Lua code in batch mode when no Step 1-4 MCP tool fits.

    NEVER write custom Lua or local pixel scripts before checking dedicated tools first:
    call `search_tools` — dedicated tools already exist for 1px outlines, HSL/brightness/contrast,
    convolution filters, Bayer dithering, cross-sprite layer copying, composite-to-layer creation,
    slices, spritesheets, pixel text, tilemaps, animation tweening, and scene QA.
    The full API is documented at https://www.aseprite.org/api/. Anything the
    curated tools do can also be done here — they are Lua underneath.

    Essentials for batch-mode scripts:
    - When filename is given, it is opened first and available as
      app.activeSprite.
    - By default the script manages persistence with spr:saveAs(spr.filename).
      With auto_save=True the tool opens a working copy and publishes the
      original target sprite after the script succeeds.
    - In Lua 5.4, use x^y and math.atan(y, x).
    - newCel copies the Image argument. Fill it before newCel or draw on
      the returned cel.image.
    - Use print() for script output and review for checks on the saved pixels.
    - Coordinates on cel images are cel-local: offset sprite-global
      coordinates by cel.position before getPixel/putPixel.

    WARNING: this executes unrestricted code (including io/os access)
    on the host running Aseprite. Only pass scripts you trust.

    Args:
        script: Lua source code to execute
        filename: Aseprite file to open before running (optional; defaults to
            the session's active file, or no file when nothing is anchored)
        auto_save: Publish the target sprite after successful execution. Requires a native project.
        review: Optional inline review of the saved frame and selected cels. Requires a native project.
    """
    if not script.strip():
        raise ToolError("Script cannot be empty")
    if auto_save or review is not None:
        target = native_project_path(prepare_filename(filename))
    else:
        target = prepare_filename(filename) if filename else get_active_file()

    cache = ctx.request_context.lifespan_context if ctx is not None else None
    prepared_review = prepare_edit_review(target, review, cache) if review is not None else None
    summary = "Run lua script completed"
    if auto_save and prepared_review is not None:
        execution, reviewed, images = await edit_and_sample(
            prepared_review, lambda options: execute_managed_script(script, target, review=options),
        )
        return _reviewed_output(target, review, summary, execution.stdout, reviewed, images)
    if auto_save:
        stdout = (await execute_managed_script(script, target)).stdout
    elif prepared_review is not None:
        before = await to_thread(_project_digest, target)
        stdout = await AsepriteCommand.execute_user_script(script, target)
        try:
            after = await to_thread(_project_digest, target)
        except OSError:
            status = "unavailable"
        else:
            status = "unchanged" if before == after else "changed_on_disk"
    else:
        try:
            stdout = await AsepriteCommand.execute_user_script(script, target)
        except ToolError as exc:
            if target is None:
                raise ToolError(f"{exc}; no active project — call create_canvas (step 1) first or pass filename") from exc
            raise

    if prepared_review is None:
        script_data = ScriptOutput(stdout=stdout)
        return image_tool_result(
            ToolOutput(
                summary=summary,
                data=script_data,
                next=build_next_steps("run_lua_script", arguments={"filename": target}, data=script_data),
            ),
            [],
        )
    reviewed, images = await review_after_write(prepared_review, status)
    if status == "unchanged":
        reviewed.warnings.append(ReviewWarning(
            code="unchanged_on_disk", message="The target file has identical contents after execution. Check the script's save call if you expected an edit.",
        ))
    return _reviewed_output(target, review, summary, stdout, reviewed, images)


def _reviewed_output(target, review, summary, stdout, reviewed, images):
    reviewed_data = ReviewedScriptOutput(filename=target, stdout=stdout, **dict(reviewed))
    return image_tool_result(
        ToolOutput(
            summary=summary,
            data=reviewed_data,
            next=build_next_steps("run_lua_script", arguments={"filename": target, "review": review}, data=reviewed_data),
        ),
        images,
    )
