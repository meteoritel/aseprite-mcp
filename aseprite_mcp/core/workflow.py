"""Thin workflow next-step catalog validation, call_tool wrapping, and shared guidance builders."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import logging
from typing import Any, Literal

from ..tool_catalog import TOOL_CATALOG
from .contracts import LayerPath, NextStep

_logger = logging.getLogger(__name__)


def next_step(
    target: str,
    *,
    when: str,
    args: Mapping[str, Any] | None = None,
    missing: Sequence[str] = (),
) -> NextStep:
    """Resolve a catalog target into a core or call_tool-wrapped NextStep."""
    spec = TOOL_CATALOG[target]
    payload = dict(args) if args is not None else {}
    if spec.invocation == "call_tool":
        return NextStep(
            tool="call_tool",
            step=spec.stage.step,
            when=when,
            missing_args=list(missing),
            args={"name": target, "arguments": payload},
        )
    return NextStep(
        tool=target,
        step=spec.stage.step,
        when=when,
        args=payload,
        missing_args=list(missing),
    )


def search_step(
    query: str,
    *,
    when: str,
    detail: Literal["brief", "call", "full"] = "call",
    limit: int = 1,
) -> NextStep:
    """Build a discovery lookup NextStep without requiring a catalog entry for search_tools."""
    return NextStep(
        tool="search_tools",
        step=0,
        when=when,
        args={"query": query, "detail": detail, "limit": limit},
    )


def safe_next(builder: Callable[..., list[NextStep]], *args: Any, **kwargs: Any) -> list[NextStep]:
    """Run a receipt-owned guidance builder; degrade to empty next rather than failing a completed call."""
    try:
        return builder(*args, **kwargs)
    except Exception:
        _logger.warning("Failed to build next-step guidance; degrading next to empty list", exc_info=True)
        return []


def export_frame_step(filename: str, frame: int) -> NextStep:
    return next_step(
        "export_frame",
        when=("export the approved full frame as PNG. For a Minecraft item, preflight export_minecraft_texture "
              "with dry_run=true instead; use export_static_textures for separate PNGs."),
        args={"filename": filename, "frame_index": frame},
        missing=("output_filename",),
    )


def edit_target_step(filename: str, frame: int, layer_path: LayerPath | None) -> NextStep:
    if layer_path is None:
        return next_step(
            "get_sprite_info",
            when="choose a drawable layer in the project",
            args={"filename": filename},
        )

    return next_step(
        "review_frame",
        when="select the exact layer, frame and a small region before patching; copy non-null cel.edit and keep snapshot_id",
        args={"filename": filename, "frame_index": frame, "layer_name": layer_path, "grid_mode": "full"},
        missing=("region",),
    )


def edit_project_steps(filename: str, frame: int | None) -> list[NextStep]:
    if frame is None:
        return [next_step("get_sprite_info", when="choose a frame to review", args={"filename": filename})]
    return [
        next_step(
            "review_frame",
            when="check the edited frame at 1× on the target backgrounds before refining or exporting",
            args={"filename": filename, "frame_index": frame, "preview_scale": "auto", "grid_mode": "none",
                  "thumbnail_sizes": ["native"]},
        ),
        export_frame_step(filename, frame),
    ]


def inspect_project_steps(filename: str, frame: int = 1) -> list[NextStep]:
    return [
        next_step(
            "get_sprite_info",
            when="identify layers and frames before editing",
            args={"filename": filename},
        ),
        next_step(
            "review_frame",
            when="visually preview the frame",
            args={"filename": filename, "frame_index": frame, "grid_mode": "none"},
        ),
    ]


def reference_steps(filename: str, size: Mapping[str, int] | None = None) -> list[NextStep]:
    dimensions = dict(size) if size else {}
    return [
        next_step(
            "create_canvas",
            when="supply a new native project path and choose the canvas dimensions",
            args=dimensions,
            missing=("filename",) if dimensions else ("filename", "width", "height"),
        ),
        next_step(
            "review_contact_sheet",
            when="append other filenames to compare with this reference",
            args={"filenames": [filename]},
        ),
    ]
