"""Invoke packaged Aseprite Lua operations through request and result files."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, BinaryIO, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, TypeAdapter, ValidationError

from .commands import AsepriteCommand, MAX_OUTPUT_BYTES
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
class LuaBatch:
    directory: Path
    operation: str
    arguments: Mapping[str, object]
    filename: str | None
    project_output: Path | None = None
    review: Mapping[str, object] | None = None

    @property
    def result_path(self) -> Path:
        return self.directory / "results.jsonl"

    async def run(self) -> str:
        request = self.directory / "request.json"
        payload: dict[str, object] = {"operation": self.operation, "arguments": dict(self.arguments)}
        if self.project_output is not None:
            payload["project_output"] = str(self.project_output)
        if self.review is not None:
            payload["review"] = dict(self.review)
        request.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")

        args = ["--batch"]
        if self.filename is not None:
            args.append(self.filename)
        args.extend([
            "--script-param", f"runtime={_RUNTIME}",
            "--script-param", f"request={request}",
            "--script-param", f"result={self.result_path}",
            "--script", str(_RUNTIME / "run.lua"),
        ])
        return await AsepriteCommand.run_command(args)

    def open_results(self) -> BinaryIO:
        try:
            return self.result_path.open("rb")
        except OSError as exc:
            raise ToolError(f"Aseprite did not return a readable result for {self.operation}: {exc}") from exc


type LuaBatchRunner = Callable[[LuaBatch], Awaitable[str]]


def read_result[T](stream: BinaryIO, result_type: type[T], operation: str, *, final: bool = True) -> T:
    read = stream.read if final else stream.readline
    encoded = read(MAX_OUTPUT_BYTES + 2)
    if len(encoded) > MAX_OUTPUT_BYTES + 1:
        raise ToolError(f"Aseprite result for {operation} exceeded {MAX_OUTPUT_BYTES} bytes")
    if not encoded.endswith(b"\n"):
        raise ToolError(f"Aseprite returned an incomplete result for {operation}")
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
    try:
        with TemporaryDirectory(prefix="aseprite-operation-") as directory:
            batch = LuaBatch(Path(directory), operation, arguments, filename)
            await batch.run()
            with batch.open_results() as results:
                return read_result(results, result_type, operation)
    except OSError as exc:
        raise ToolError(f"Could not prepare Aseprite operation {operation}: {exc}") from exc
