"""Inspect process arguments without launching any subprocess."""

import asyncio
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from aseprite_mcp import __main__ as cli
from aseprite_mcp.core import commands
from support import run

pytestmark = pytest.mark.unit


def test_batch_and_check_never_inherit_protocol_input(monkeypatch):
    location = commands.AsepriteLocation("editor", "fixture")
    monkeypatch.setattr(commands, "resolve_aseprite_executable", lambda: location)
    monkeypatch.setattr(cli, "resolve_aseprite_executable", lambda: location)
    streams = SimpleNamespace(read=AsyncMock(return_value=b""))
    process = SimpleNamespace(stdout=streams, stderr=streams, wait=AsyncMock(), returncode=0)
    spawn = AsyncMock(return_value=process)
    check = Mock(return_value=subprocess.CompletedProcess([], 0, "Aseprite 1.3", ""))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(subprocess, "run", check)

    run(commands.AsepriteCommand.run_command(["--batch"]))
    assert cli._check_aseprite().ok
    assert spawn.call_args.kwargs["stdin"] == subprocess.DEVNULL
    assert spawn.call_args.kwargs["stdout"] == spawn.call_args.kwargs["stderr"] == subprocess.PIPE
    assert check.call_args.kwargs["stdin"] == subprocess.DEVNULL
    assert check.call_args.kwargs["capture_output"]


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
