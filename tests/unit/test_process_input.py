"""Inspect process arguments without launching any subprocess."""

import asyncio
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from aseprite_mcp.core import commands
from support import run

pytestmark = pytest.mark.unit


def test_batch_never_inherits_protocol_input(monkeypatch):
    location = commands.AsepriteLocation("editor", "fixture")
    monkeypatch.setattr(commands, "resolve_aseprite_executable", lambda: location)
    streams = SimpleNamespace(read=AsyncMock(return_value=b""))
    process = SimpleNamespace(stdout=streams, stderr=streams, wait=AsyncMock(), returncode=0)
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)

    run(commands.AsepriteCommand.run_command(["--batch"]))
    assert spawn.call_args.kwargs["stdin"] == subprocess.DEVNULL
    assert spawn.call_args.kwargs["stdout"] == spawn.call_args.kwargs["stderr"] == subprocess.PIPE


@pytest.mark.skipif(os.name != "nt", reason="taskkill is Windows-only")
def test_windows_tree_cleanup_detaches_stdin(monkeypatch):
    process = SimpleNamespace(returncode=None, pid=121, kill=Mock(), wait=AsyncMock())
    killer = SimpleNamespace(wait=AsyncMock())
    spawn = AsyncMock(return_value=killer)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)

    run(commands._terminate_process(process))
    assert spawn.call_args.args[0] == "taskkill"
    assert spawn.call_args.kwargs["stdin"] == subprocess.DEVNULL
    killer.wait.assert_awaited_once()
    process.wait.assert_awaited_once()
