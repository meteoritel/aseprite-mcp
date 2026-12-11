"""Invoke packaged Aseprite Lua operations through request and result files."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, TypeAdapter, ValidationError

from .commands import AsepriteCommand, AsepriteProcessError, MAX_OUTPUT_BYTES
from .contracts import ContractModel


_RUNTIME = Path(__file__).resolve().parents[1] / "lua_runtime"


class _OperationSuccess[T](ContractModel):
    ok: Literal[True]
    value: T


class _OperationFailure(ContractModel):
    ok: Literal[False]
    error: str


type _OperationResponse[T] = Annotated[_OperationSuccess[T] | _OperationFailure, Field(discriminator="ok")]


@dataclass(frozen=True, slots=True)
class OperationOutput[T]:
    value: T
    stdout: str
    review_error: ToolError | None


def read_operation_result[T](path: Path, result_type: type[T], operation: str) -> T:
    try:
        with path.open("rb") as result_file:
            encoded = result_file.read(MAX_OUTPUT_BYTES + 1)
    except OSError as exc:
        raise ToolError(f"Aseprite did not return a readable result for {operation}: {exc}") from exc
    if len(encoded) > MAX_OUTPUT_BYTES:
        raise ToolError(f"Aseprite result for {operation} exceeded {MAX_OUTPUT_BYTES} bytes")
    try:
        response = TypeAdapter(_OperationResponse[result_type]).validate_json(encoded, strict=True)
    except ValidationError as exc:
        raise ToolError(f"Aseprite returned an invalid result for {operation}: {exc}") from exc
    if isinstance(response, _OperationFailure):
        raise ToolError(response.error)
    return response.value


async def run_operation[T](
    operation: str,
    arguments: Mapping[str, object],
    result_type: type[T],
    *,
    filename: str | None = None,
) -> T:
    outcome = await invoke_operation(operation, arguments, result_type, filename=filename)
    return outcome.value


async def invoke_operation[T](
    operation: str,
    arguments: Mapping[str, object],
    result_type: type[T],
    *,
    filename: str | None = None,
    project_output: Path | None = None,
    review: Mapping[str, object] | None = None,
) -> OperationOutput[T]:
    try:
        with TemporaryDirectory(prefix="aseprite-operation-") as directory:
            request = Path(directory) / "request.json"
            result = Path(directory) / "result.json"
            payload: dict[str, object] = {"operation": operation, "arguments": dict(arguments)}
            if project_output is not None:
                payload["project_output"] = str(project_output)
            if review is not None:
                payload["review"] = dict(review)
            request.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")

            args = ["--batch"]
            if filename is not None:
                args.append(filename)
            args.extend([
                "--script-param", f"runtime={_RUNTIME}",
                "--script-param", f"request={request}",
                "--script-param", f"result={result}",
                "--script", str(_RUNTIME / "run.lua"),
            ])
            try:
                stdout = await AsepriteCommand.run_command(args)
            except AsepriteProcessError as exc:
                if review is None or not result.is_file():
                    raise
                value = read_operation_result(result, result_type, operation)
                return OperationOutput(value, exc.stdout, exc)
            value = read_operation_result(result, result_type, operation)
            return OperationOutput(value, stdout, None)
    except OSError as exc:
        raise ToolError(f"Could not prepare Aseprite operation {operation}: {exc}") from exc
