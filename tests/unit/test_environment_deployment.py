"""Unit tests for Aseprite auto-discovery, .env path guards, and CLI environment checks."""

import os
from pathlib import Path
import sys

from mcp.server.mcpserver.exceptions import ToolError
import pytest

from aseprite_mcp.__main__ import main
from aseprite_mcp.core import commands, state

pytestmark = pytest.mark.unit


def test_control_character_paths_fail_fast_with_windows_dotenv_hint(monkeypatch):
    corrupted = "C:\\tools\\\x07seprite.exe"
    monkeypatch.setenv("ASEPRITE_PATH", corrupted)
    with pytest.raises(ToolError, match="control characters"):
        commands.resolve_aseprite_executable()

    monkeypatch.setenv("ASEPRITE_MCP_WORKSPACE", "C:\\proj\\\x07rt")
    with pytest.raises(ToolError, match="double quotes"):
        state.get_configured_workspace_dir()


def test_configured_directory_path_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("ASEPRITE_PATH", str(tmp_path))
    with pytest.raises(ToolError, match="points to a directory"):
        commands.resolve_aseprite_executable()


def test_explicit_aseprite_path_does_not_fallback_to_auto_discovery(tmp_path, monkeypatch):
    fake_install = tmp_path / "Aseprite.exe"
    fake_install.write_text("stub", encoding="utf-8")
    monkeypatch.setattr(commands, "_standard_aseprite_paths", lambda: [fake_install])
    monkeypatch.setenv("ASEPRITE_PATH", str(tmp_path / "does-not-exist"))

    location = commands.resolve_aseprite_executable()
    assert location.executable is None
    assert location.source == "env"
    assert location.configured == str(tmp_path / "does-not-exist")


def test_unset_aseprite_path_discovers_path_then_standard_install(tmp_path, monkeypatch):
    monkeypatch.delenv("ASEPRITE_PATH", raising=False)
    fake_install = tmp_path / "Aseprite.exe"
    fake_install.write_text("stub", encoding="utf-8")
    monkeypatch.setattr(commands, "_standard_aseprite_paths", lambda: [fake_install])

    # When PATH has aseprite, PATH wins over standard install paths.
    monkeypatch.setattr(commands.shutil, "which", lambda name: "/usr/bin/aseprite" if name == "aseprite" else None)
    via_path = commands.resolve_aseprite_executable()
    assert via_path.executable == "/usr/bin/aseprite"
    assert via_path.source == "PATH"

    # When PATH does not have aseprite, standard install paths are checked.
    monkeypatch.setattr(commands.shutil, "which", lambda _name: None)
    via_auto = commands.resolve_aseprite_executable()
    assert via_auto.executable == str(fake_install)
    assert via_auto.source == "auto"


def test_steam_library_folders_vdf_discovers_secondary_library(tmp_path):
    steam_dir = tmp_path / "Steam"
    steamapps = steam_dir / "steamapps"
    steamapps.mkdir(parents=True)
    second_library = tmp_path / "SteamLibrary"
    escaped = str(second_library).replace("\\", "\\\\")
    (steamapps / "libraryfolders.vdf").write_text(
        f'"libraryfolders"\n{{\n\t"1"\n\t{{\n\t\t"path"\t\t"{escaped}"\n\t}}\n}}\n',
        encoding="utf-8",
    )

    roots = commands._steam_library_roots(steam_dir)
    assert steam_dir in roots
    assert second_library in roots


def test_dotenv_loader_preserves_existing_process_environment(tmp_path, monkeypatch):
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "ASEPRITE_TEST_EXISTING=from_dotenv\nASEPRITE_TEST_ONLY_DOTENV=from_dotenv_only\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ASEPRITE_TEST_EXISTING", "from_process")
    monkeypatch.delenv("ASEPRITE_TEST_ONLY_DOTENV", raising=False)

    loaded = commands._load_repo_dotenv(dotenv_file)
    try:
        assert os.environ["ASEPRITE_TEST_EXISTING"] == "from_process"
        assert os.environ["ASEPRITE_TEST_ONLY_DOTENV"] == "from_dotenv_only"
        assert loaded == {"ASEPRITE_TEST_ONLY_DOTENV": "from_dotenv_only"}
    finally:
        os.environ.pop("ASEPRITE_TEST_ONLY_DOTENV", None)


def test_cli_check_passes_with_runnable_binary_and_writable_workspace(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASEPRITE_PATH", sys.executable)
    monkeypatch.setenv("ASEPRITE_MCP_WORKSPACE", str(tmp_path))

    exit_code = main(["check"])
    output = capsys.readouterr().out
    assert exit_code == 0, output
    assert "[OK] python:" in output
    assert "[OK] dependencies:" in output
    assert "[OK] assets:" in output
    assert "[OK] aseprite:" in output
    assert "[OK] workspace:" in output


def test_cli_check_reports_missing_aseprite_and_missing_workspace(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASEPRITE_PATH", str(tmp_path / "missing-aseprite"))
    monkeypatch.setenv("ASEPRITE_MCP_WORKSPACE", str(tmp_path / "missing-workspace"))

    exit_code = main(["check"])
    output = capsys.readouterr().out
    assert exit_code == 1
    assert "[FAIL] aseprite:" in output
    assert "[FAIL] workspace:" in output
