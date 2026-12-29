"""Unified tool resolution, contract validation, scheduling, and error normalization."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from importlib import import_module
import logging
from typing import Any

from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ResourceError, ToolError, UnexpectedResourceError, UnexpectedToolError
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS, CallToolResult, TextContent
from pydantic import ValidationError

from .core.concurrency import resource_locks
from .core.contracts import ContractTool, ContractValidationError, StructuredToolError
from .core.state import bind_active_file
from .tool_catalog import TOOL_CATALOG, ToolSpec
from .tool_discovery import ToolDiscovery, create_discovery

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RegisteredTool:
    contract: ContractTool
    spec: ToolSpec | None = None


def load_catalog_tool(spec: ToolSpec) -> ContractTool:
    """Import a catalog tool implementation, build its ContractTool, and validate catalog examples."""
    module = import_module(f".tools.{spec.module}", __package__)
    fn = getattr(module, spec.name)
    tool = ContractTool.from_function(
        fn,
        description=f"[{spec.stage.label}] {fn.__doc__}",
        exclusive_arguments=spec.exclusive_arguments,
        unknown_argument_hints=dict(spec.unknown_argument_hints),
    )
    if not spec.examples or not spec.terms:
        raise ValueError(f"Tool {spec.name} requires examples and search terms")
    for example in spec.examples:
        tool.validate_example(example)
    return tool


class ToolDispatcher:
    """Single execution pipeline shared by direct-name and call_tool entry adapters."""

    def __init__(
        self,
        catalog_tools: Mapping[str, ContractTool],
        specs: Mapping[str, ToolSpec] = TOOL_CATALOG,
    ) -> None:
        self._specs = specs
        self._catalog = {
            name: RegisteredTool(contract=tool, spec=specs[name])
            for name, tool in catalog_tools.items()
        }
        self._discovery: ToolDiscovery = create_discovery(catalog_tools, specs=specs)
        for discovery_tool in self._discovery.public_tools:
            if discovery_tool.name in self._catalog:
                raise ValueError("Discovery tool name already exists in the tool catalog")

        self._direct: dict[str, RegisteredTool] = {
            name: entry
            for name, entry in self._catalog.items()
            if specs[name].invocation == "direct"
        }
        self._direct[self._discovery.search_tool.name] = RegisteredTool(contract=self._discovery.search_tool)
        self._call_tool = self._discovery.call_tool_contract

    @classmethod
    def from_catalog(cls, specs: Mapping[str, ToolSpec] = TOOL_CATALOG) -> ToolDispatcher:
        catalog_tools = {spec.name: load_catalog_tool(spec) for spec in specs.values()}
        return cls(catalog_tools, specs=specs)

    @property
    def public_tools(self) -> list[ContractTool]:
        direct_catalog = [
            entry.contract
            for name, entry in self._catalog.items()
            if self._specs[name].invocation == "direct"
        ]
        return [*direct_catalog, *self._discovery.public_tools]

    async def call(
        self,
        name: str,
        arguments: dict[str, Any],
        context: Context[Any, Any],
    ) -> CallToolResult:
        if name == self._call_tool.name:
            return await self._call_extension(arguments, context)
        entry = self._resolve_direct(name)
        return await self._execute(entry, arguments, context)

    def _resolve_direct(self, name: str) -> RegisteredTool:
        entry = self._direct.get(name)
        if entry is not None:
            return entry
        spec = self._specs.get(name)
        if spec is not None and spec.invocation == "call_tool":
            raise MCPError(
                INVALID_PARAMS,
                f"'{name}' is an extension tool. Use call_tool(name='{name}', arguments=...).",
            )
        raise MCPError(INVALID_PARAMS, f"Unknown tool '{name}'")

    async def _call_extension(
        self,
        outer_arguments: dict[str, Any],
        context: Context[Any, Any],
    ) -> CallToolResult:
        try:
            target_name, target_arguments = self._parse_call_tool_envelope(outer_arguments)
            entry = self._resolve_extension(target_name)
        except ContractValidationError as exc:
            return self._validation_result(exc)
        except ToolError as exc:
            return self._tool_error_result(self._call_tool.name, exc)
        return await self._execute(entry, target_arguments, context)

    def _parse_call_tool_envelope(self, outer_arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        self._call_tool.reject_unknown_arguments(outer_arguments)
        try:
            parsed = self._call_tool.fn_metadata.arg_model.model_validate(outer_arguments, strict=True)
        except ValidationError as exc:
            raise self._call_tool.validation_error_from_pydantic(exc) from exc
        envelope = parsed.model_dump_one_level()
        return envelope["name"], envelope["arguments"]

    def _resolve_extension(self, name: str) -> RegisteredTool:
        entry = self._catalog.get(name)
        if entry is None:
            raise ToolError(self._discovery.unknown_extension_message(name))
        if self._specs[name].invocation != "call_tool":
            raise ToolError(f"'{name}' is a core tool; call {name} directly with its arguments.")
        return entry

    async def _execute(
        self,
        entry: RegisteredTool,
        arguments: dict[str, Any],
        context: Context[Any, Any],
    ) -> CallToolResult:
        tool = entry.contract
        try:
            validated = tool.validate_arguments(arguments)
            raw = await self._invoke(entry, validated, context)
            return tool.convert_result(raw)
        except MCPError:
            raise
        except ContractValidationError as exc:
            return self._validation_result(exc)
        except StructuredToolError as exc:
            _logger.info("Tool %r failed: %r", tool.name, str(exc))
            return CallToolResult(
                content=[TextContent(type="text", text=f"Error executing tool {tool.name}: {exc}")],
                structured_content=exc.payload.model_dump(mode="json"),
                is_error=True,
            )
        except (UnexpectedToolError, UnexpectedResourceError) as exc:
            _logger.exception("Tool %r raised an unexpected exception", tool.name)
            return CallToolResult(
                content=[TextContent(type="text", text=f"Error executing tool {tool.name}: {exc}")],
                is_error=True,
            )
        except (ToolError, ResourceError) as exc:
            return self._tool_error_result(tool.name, exc)
        except Exception:
            _logger.exception("Tool %r raised an unexpected exception", tool.name)
            return CallToolResult(
                content=[TextContent(type="text", text=f"Error executing tool {tool.name}")],
                is_error=True,
            )

    async def _invoke(
        self,
        entry: RegisteredTool,
        validated: dict[str, Any],
        context: Context[Any, Any],
    ) -> Any:
        tool = entry.contract
        injected = {tool.context_kwarg: context} if tool.context_kwarg is not None else {}
        if entry.spec is None:
            return await tool.fn_metadata.call_fn(tool.fn, tool.is_async, validated, injected)

        with bind_active_file():
            if entry.spec.resources is None:
                return await tool.fn_metadata.call_fn(tool.fn, tool.is_async, validated, injected)
            async with resource_locks.acquire(entry.spec.resources(validated)):
                return await tool.fn_metadata.call_fn(tool.fn, tool.is_async, validated, injected)

    @staticmethod
    def _validation_result(exc: ContractValidationError) -> CallToolResult:
        fields = sorted({issue.field for issue in exc.payload.issues})
        _logger.info("Tool %r rejected arguments: %r", exc.payload.tool, fields)
        return CallToolResult(
            content=[TextContent(type="text", text=str(exc))],
            structured_content=exc.payload.model_dump(mode="json", exclude_none=True),
            is_error=True,
        )

    @staticmethod
    def _tool_error_result(tool_name: str, exc: ToolError | ResourceError) -> CallToolResult:
        _logger.info("Tool %r failed: %r", tool_name, str(exc))
        return CallToolResult(
            content=[TextContent(type="text", text=f"Error executing tool {tool_name}: {exc}")],
            is_error=True,
        )
