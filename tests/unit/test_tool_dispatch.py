"""Unit tests for unified core/extension tool dispatch, validation, and error normalization."""

from __future__ import annotations

import asyncio
from io import BytesIO
from typing import Literal

from PIL import Image
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS
import pytest

from aseprite_mcp import AsepriteServer
from aseprite_mcp.core.contracts import (
    ContractModel,
    ContractTool,
    ExclusiveArguments,
    StructuredToolError,
    ToolOutput,
)
from aseprite_mcp.tool_catalog import TOOL_CATALOG, Stage, ToolSpec, ToolTier
from aseprite_mcp.tool_dispatch import ToolDispatcher
from support import run


class _EchoPayload(ContractModel):
    value: int


class _BudgetPayload(ContractModel):
    code: str
    limit: int


class _CountingContractTool(ContractTool):
    validate_calls: int = 0
    convert_calls: int = 0

    def validate_arguments(self, arguments):
        self.validate_calls += 1
        return super().validate_arguments(arguments)

    def convert_result(self, result):
        self.convert_calls += 1
        return super().convert_result(result)


def _sample_png() -> bytes:
    buf = BytesIO()
    Image.new("RGBA", (2, 2), (10, 20, 30, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _spec(
    name: str,
    tier: ToolTier,
    *,
    resources=None,
    exclusive_arguments: tuple[ExclusiveArguments, ...] = (),
) -> ToolSpec:
    return ToolSpec(
        module="synthetic",
        category="synthetic",
        name=name,
        tier=tier,
        stage=Stage.UTILITY,
        effect="read",
        intent_group=name,
        terms=(name,),
        examples=({},),
        resources=resources,
        exclusive_arguments=exclusive_arguments,
    )


def _build_server(
    catalog_tools: dict[str, ContractTool],
    specs: dict[str, ToolSpec],
) -> AsepriteServer:
    dispatcher = ToolDispatcher(catalog_tools, specs=specs)
    return AsepriteServer("test-aseprite", dispatcher=dispatcher)


def test_extension_call_executes_single_validation_lock_body_and_result_conversion():
    events: list[str] = []
    seen_contexts: list[Context] = []

    def plan_locks(args):
        events.append(f"lock:{args['value']}")
        return []

    async def ext_paint(
        ctx: Context,
        value: int = 1,
        with_png: bool = False,
        mode_a: str | None = None,
        mode_b: str | None = None,
    ) -> ToolOutput[_EchoPayload]:
        """Paint synthetic output.

        Args:
            value: Sample integer.
            with_png: Attach a PNG block.
            mode_a: Option A.
            mode_b: Option B.
        """
        events.append(f"body:{value}")
        seen_contexts.append(ctx)
        pngs = [_sample_png()] if with_png else []
        return ToolOutput(summary="ok", data=_EchoPayload(value=value), pngs=pngs)

    exclusive = (ExclusiveArguments(("mode_a", "mode_b"), "Choose either mode_a or mode_b"),)
    tool = _CountingContractTool.from_function(ext_paint, exclusive_arguments=exclusive)
    specs = {"ext_paint": _spec("ext_paint", "extension", resources=plan_locks, exclusive_arguments=exclusive)}
    server = _build_server({"ext_paint": tool}, specs)

    result = run(server.call_tool("call_tool", {
        "name": "ext_paint",
        "arguments": {"value": 7, "with_png": True},
    }))

    assert not result.is_error
    assert tool.validate_calls == 1
    assert tool.convert_calls == 1
    assert events == ["lock:7", "body:7"]
    assert len(seen_contexts) == 1 and isinstance(seen_contexts[0], Context)
    assert result.structured_content["data"] == {"value": 7}
    assert len(result.content) == 2
    assert result.content[1].type == "image"
    assert result.content[1].mime_type == "image/png"


@pytest.mark.parametrize("tier", ["core", "extension"])
def test_core_and_extension_error_normalization_parity(tier: ToolTier):
    async def probe(
        mode: Literal["ok", "structured", "tool_error", "crash", "unexpected_tool"] = "ok",
        number: float = 1.0,
        opt_a: str | None = None,
        opt_b: str | None = None,
    ) -> ToolOutput[_EchoPayload]:
        """Probe error normalization.

        Args:
            mode: Failure mode.
            number: Finite number.
            opt_a: Option A.
            opt_b: Option B.
        """
        if mode == "structured":
            raise StructuredToolError("budget hit", _BudgetPayload(code="limit", limit=10))
        if mode == "tool_error":
            raise ToolError("business failure")
        if mode == "unexpected_tool":
            raise UnexpectedToolError("inner crash")
        if mode == "crash":
            raise RuntimeError("secret stack info")
        return ToolOutput(summary="ok", data=_EchoPayload(value=int(number)))

    name = f"{tier}_probe"
    exclusive = (ExclusiveArguments(("opt_a", "opt_b"), "Choose either opt_a or opt_b"),)
    tool = ContractTool.from_function(probe, name=name, exclusive_arguments=exclusive)
    server = _build_server({name: tool}, {name: _spec(name, tier, exclusive_arguments=exclusive)})

    def invoke(args: dict):
        if tier == "core":
            return run(server.call_tool(name, args))
        return run(server.call_tool("call_tool", {"name": name, "arguments": args}))

    for bad_args, expected_code in [
        ({"unknown": 1}, "unknown_argument"),
        ({"number": "3"}, "float_type"),
        ({"number": float("nan")}, "non_finite_number"),
        ({"opt_a": "x", "opt_b": "y"}, "exclusive_arguments"),
    ]:
        res = invoke(bad_args)
        assert res.is_error is True
        text = res.content[0].text
        assert text.count("Error executing tool") == 1
        assert f"Error executing tool {name}:" in text
        assert "call_tool →" not in text
        assert res.structured_content["write_status"] == "not_started"
        assert res.structured_content["stage"] == "validation"
        assert res.structured_content["tool"] == name
        assert any(issue["code"] == expected_code for issue in res.structured_content["issues"])

    structured = invoke({"mode": "structured"})
    assert structured.is_error is True
    assert structured.content[0].text == f"Error executing tool {name}: budget hit"
    assert structured.structured_content == {"code": "limit", "limit": 10}

    business = invoke({"mode": "tool_error"})
    assert business.is_error is True
    assert business.content[0].text == f"Error executing tool {name}: business failure"
    assert business.structured_content is None

    unexpected_tool = invoke({"mode": "unexpected_tool"})
    assert unexpected_tool.is_error is True
    assert unexpected_tool.content[0].text == f"Error executing tool {name}: inner crash"
    assert unexpected_tool.structured_content is None

    crash = invoke({"mode": "crash"})
    assert crash.is_error is True
    assert crash.content[0].text == f"Error executing tool {name}"
    assert "secret stack info" not in crash.content[0].text
    assert crash.structured_content is None


def test_call_tool_envelope_and_routing_errors():
    async def core_fn() -> ToolOutput[_EchoPayload]:
        """Core tool."""
        return ToolOutput(summary="ok", data=_EchoPayload(value=1))

    async def ext_fn() -> ToolOutput[_EchoPayload]:
        """Extension tool."""
        return ToolOutput(summary="ok", data=_EchoPayload(value=2))

    tools = {
        "core_fn": ContractTool.from_function(core_fn),
        "ext_fn": ContractTool.from_function(ext_fn),
    }
    specs = {
        "core_fn": _spec("core_fn", "core"),
        "ext_fn": _spec("ext_fn", "extension"),
    }
    server = _build_server(tools, specs)

    for bad_envelope, expected_field in [
        ({"name": "ext_fn", "arguments": {}, "extra": 1}, "extra"),
        ({"name": "ext_fn", "arguments": "{}"}, "arguments"),
        ({"name": "ext_fn"}, "arguments"),
        ({"name": 123, "arguments": {}}, "name"),
    ]:
        reply = run(server.call_tool("call_tool", bad_envelope))
        assert reply.is_error is True
        assert reply.structured_content["write_status"] == "not_started"
        assert reply.structured_content["stage"] == "validation"
        assert reply.structured_content["tool"] == "call_tool"
        assert any(issue["field"] == expected_field for issue in reply.structured_content["issues"])

    core_via_proxy = run(server.call_tool("call_tool", {"name": "core_fn", "arguments": {}}))
    assert core_via_proxy.is_error is True
    assert core_via_proxy.structured_content is None
    assert core_via_proxy.content[0].text == (
        "Error executing tool call_tool: 'core_fn' is a core tool; call core_fn directly with its arguments."
    )

    for bad_name in ("missing_ext", "search_tools", "call_tool"):
        unknown_via_proxy = run(server.call_tool("call_tool", {"name": bad_name, "arguments": {}}))
        assert unknown_via_proxy.is_error is True
        assert unknown_via_proxy.structured_content is None
        text = unknown_via_proxy.content[0].text
        assert text.startswith("Error executing tool call_tool: Unknown extension tool ")
        assert "Candidates:" in text

    with pytest.raises(MCPError) as ext_direct:
        run(server.call_tool("ext_fn", {}))
    assert ext_direct.value.error.code == INVALID_PARAMS
    assert "call_tool(name='ext_fn'" in ext_direct.value.error.message

    with pytest.raises(MCPError) as unknown_direct:
        run(server.call_tool("does_not_exist", {}))
    assert unknown_direct.value.error.code == INVALID_PARAMS
    assert "Unknown tool 'does_not_exist'" in unknown_direct.value.error.message


def test_public_tools_follow_invocation_and_reject_discovery_name_collision():
    dispatcher = ToolDispatcher.from_catalog()
    public_names = [tool.name for tool in dispatcher.public_tools]
    expected_direct = [spec.name for spec in TOOL_CATALOG.values() if spec.invocation == "direct"]
    assert public_names == [*expected_direct, "search_tools", "call_tool"]

    async def colliding() -> ToolOutput[_EchoPayload]:
        """Colliding tool."""
        return ToolOutput(summary="ok", data=_EchoPayload(value=0))

    for reserved in ("search_tools", "call_tool"):
        tool = ContractTool.from_function(colliding, name=reserved)
        with pytest.raises(ValueError, match="Discovery tool name already exists"):
            ToolDispatcher({reserved: tool}, specs={reserved: _spec(reserved, "core")})


def test_dispatch_preserves_mcp_error_and_cancellation():
    async def ext_signals(signal: Literal["mcp", "cancel"]) -> ToolOutput[_EchoPayload]:
        """Raise protocol or cancellation signal.

        Args:
            signal: Signal type.
        """
        if signal == "mcp":
            raise MCPError(INVALID_PARAMS, "protocol detail")
        raise asyncio.CancelledError()

    tool = ContractTool.from_function(ext_signals)
    server = _build_server({"ext_signals": tool}, {"ext_signals": _spec("ext_signals", "extension")})

    with pytest.raises(MCPError) as mcp_exc:
        run(server.call_tool("call_tool", {"name": "ext_signals", "arguments": {"signal": "mcp"}}))
    assert mcp_exc.value.error.code == INVALID_PARAMS
    assert mcp_exc.value.error.message == "protocol detail"

    with pytest.raises(asyncio.CancelledError):
        run(server.call_tool("call_tool", {"name": "ext_signals", "arguments": {"signal": "cancel"}}))
