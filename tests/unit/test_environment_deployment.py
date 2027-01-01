"""Unit tests for Aseprite auto-discovery, .env path guards, release assets, and CLI environment checks."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock
import zipfile

from mcp.server.mcpserver.exceptions import ToolError
import pytest

from aseprite_mcp.__main__ import main
from aseprite_mcp.core import commands, state
from support import verify_aseprite_binary

pytestmark = pytest.mark.unit


def _load_release_builder_module():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "build_release_assets.py"
    spec = importlib.util.spec_from_file_location("build_release_assets", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


@pytest.mark.parametrize("version", ["Aseprite 1.3", "Aseprite 1.10.2-x64", "Aseprite 1.x-dev"])
def test_cli_check_requires_isolated_batch_receipt(version, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    editor = tmp_path / "editor.exe"
    editor.touch()
    monkeypatch.setenv("ASEPRITE_PATH", os.path.join(".", editor.name))
    monkeypatch.setenv("ASEPRITE_MCP_WORKSPACE", str(tmp_path))
    check = Mock(side_effect=[
        subprocess.CompletedProcess([], 0, "", version),
        subprocess.CompletedProcess([], 0, "aseprite-mcp: ok\n", ""),
    ])
    monkeypatch.setattr(subprocess, "run", check)

    exit_code = main(["check"])
    output = capsys.readouterr().out
    assert exit_code == 0, output
    assert "[OK] python:" in output
    assert "[OK] dependencies:" in output
    assert "[OK] assets:" in output
    assert f"[OK] aseprite: {version} - {editor} (env)" in output
    assert "[OK] workspace:" in output

    identify, batch = check.call_args_list
    assert identify.args[0] == [str(editor), "--version"]
    command = batch.args[0]
    assert command[:-1] == [str(editor), "--batch", "--script-param", "probe=aseprite-mcp", "--script"]
    assert Path(command[-1]).is_file()
    for invocation in (identify, batch):
        options = invocation.kwargs
        assert options["stdin"] == subprocess.DEVNULL
        assert options["capture_output"]
        assert options["timeout"] > 0
        assert Path(options["cwd"]) != tmp_path
        assert not Path(options["cwd"]).exists()


@pytest.mark.parametrize(("response", "reason"), [
    (subprocess.CompletedProcess([], 0, "Python 3.13.0", ""), "wrong product"),
    (subprocess.CompletedProcess([], 0, "Aseprite 1.2.40", ""), "unsupported version"),
    (subprocess.CompletedProcess([], 0, "Aseprite unknown", ""), "inconclusive"),
    (subprocess.CompletedProcess([], 0, "", ""), "inconclusive"),
    (subprocess.CompletedProcess([], 1, "Aseprite 1.3", ""), "--version exited with code 1"),
    (OSError("cannot execute"), "launch failed"),
    (subprocess.TimeoutExpired("--version", 15), "inconclusive: --version timed out"),
])
def test_unverified_binary_never_runs_a_script(response, reason, monkeypatch):
    check = Mock(side_effect=[response])
    monkeypatch.setattr(subprocess, "run", check)
    with pytest.raises(pytest.fail.Exception) as failure:
        verify_aseprite_binary(sys.executable)
    assert reason in str(failure.value)
    assert f"{sys.executable} (arg)" in str(failure.value)
    check.assert_called_once()


@pytest.mark.parametrize(("response", "reason"), [
    (subprocess.CompletedProcess([], 0, "aseprite-mcp: missing JSON encode/decode", ""),
     "missing capability: JSON encode/decode"),
    (subprocess.CompletedProcess([], 0, "", ""), "inconclusive"),
    (subprocess.CompletedProcess([], 1, "aseprite-mcp: ok", ""), "inconclusive"),
    (subprocess.TimeoutExpired("--batch", 15), "inconclusive: --batch timed out"),
])
def test_cli_and_native_fixture_reject_unverified_batch(response, reason, monkeypatch, capsys):
    monkeypatch.setenv("ASEPRITE_PATH", sys.executable)
    version = subprocess.CompletedProcess([], 0, "Aseprite 1.x-dev", "")
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=[version, response, version, response]))

    assert main(["check"]) == 1
    diagnostic = f"{sys.executable} (env): {reason}"
    assert f"[FAIL] aseprite: {diagnostic}" in capsys.readouterr().out
    with pytest.raises(pytest.fail.Exception) as failure:
        verify_aseprite_binary()
    assert diagnostic in str(failure.value)


def test_cli_check_reports_missing_aseprite_and_missing_workspace(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASEPRITE_PATH", str(tmp_path / "missing-aseprite"))
    monkeypatch.setenv("ASEPRITE_MCP_WORKSPACE", str(tmp_path / "missing-workspace"))

    exit_code = main(["check"])
    output = capsys.readouterr().out
    assert exit_code == 1
    assert "[FAIL] aseprite:" in output
    assert "[FAIL] workspace:" in output


def test_repo_dotenv_path_only_matches_source_checkout(tmp_path):
    site_packages = tmp_path / "site-packages"
    (site_packages / "aseprite_mcp").mkdir(parents=True)
    (site_packages / "aseprite_mcp" / "__init__.py").write_text("", encoding="utf-8")
    (site_packages / ".env").write_text("ASEPRITE_PATH=should-not-load\n", encoding="utf-8")
    assert commands._repo_dotenv_path(site_packages) is None
    assert commands._load_repo_dotenv(None) == {}

    repo_root = tmp_path / "repo"
    (repo_root / "aseprite_mcp").mkdir(parents=True)
    (repo_root / "aseprite_mcp" / "__init__.py").write_text("", encoding="utf-8")
    (repo_root / "pyproject.toml").write_text("[project]\nname = 'aseprite-mcp'\n", encoding="utf-8")
    assert commands._repo_dotenv_path(repo_root) == repo_root / ".env"


def test_release_asset_builder_validates_tag_wheel_and_skill_zip(tmp_path):
    builder = _load_release_builder_module()
    repo_root = Path(__file__).resolve().parents[2]
    version = builder.read_package_version(repo_root)
    builder.validate_tag_version(f"v{version}", version)
    with pytest.raises(ValueError, match="does not match"):
        builder.validate_tag_version("v999.0.0", version)

    skill_zip = builder.package_skill_zip(
        repo_root / "skills" / "aseprite-mcp-use",
        tmp_path / "aseprite-mcp-use-skill.zip",
    )
    with zipfile.ZipFile(skill_zip, "r") as archive:
        names = archive.namelist()
    assert "aseprite-mcp-use/SKILL.md" in names
    assert all(name.startswith("aseprite-mcp-use/") for name in names)
    assert not any("__pycache__" in name or name.endswith(".pyc") for name in names)

    incomplete_wheel = tmp_path / "incomplete.whl"
    with zipfile.ZipFile(incomplete_wheel, "w") as archive:
        archive.writestr("aseprite_mcp/__init__.py", "")
    with pytest.raises(RuntimeError, match="missing required packaged assets"):
        builder.verify_wheel_contents(incomplete_wheel)

    complete_wheel = tmp_path / "complete.whl"
    with zipfile.ZipFile(complete_wheel, "w") as archive:
        for member in builder._REQUIRED_WHEEL_MEMBERS:
            archive.writestr(member, "ok")
    builder.verify_wheel_contents(complete_wheel)


def test_release_changelog_extraction_and_installer_rendering(tmp_path):
    builder = _load_release_builder_module()
    repo_root = Path(__file__).resolve().parents[2]

    version = builder.read_package_version(repo_root)
    repo_notes = builder.extract_changelog_section(repo_root / "CHANGELOG.md", version)
    assert repo_notes.strip()
    assert f"## [{version}]" not in repo_notes
    assert "[Unreleased]:" not in repo_notes

    sample_changelog = tmp_path / "CHANGELOG.md"
    sample_changelog.write_text(
        "# Changelog\n\n"
        "## [Unreleased]\n\n"
        "## [0.2.0] - 2027-02-01\n\n"
        "### 新增\n"
        "- 支持自定义主题 ([#42])\n\n"
        "## [0.1.0] - 2027-01-02\n\n"
        "### 新增\n"
        "- 初始版本\n\n"
        "## [0.0.1] - 2026-12-01\n\n"
        "[Unreleased]: https://example.com/compare/v0.2.0...HEAD\n"
        "[0.2.0]: https://example.com/compare/v0.1.0...v0.2.0\n"
        "[#42]: https://example.com/pull/42\n",
        encoding="utf-8",
    )
    notes_020 = builder.extract_changelog_section(sample_changelog, "0.2.0")
    assert "支持自定义主题 ([#42])" in notes_020
    assert "[#42]: https://example.com/pull/42" in notes_020
    assert "初始版本" not in notes_020
    assert "[0.2.0]:" not in notes_020

    notes_010 = builder.extract_changelog_section(sample_changelog, "0.1.0")
    assert notes_010 == "### 新增\n- 初始版本\n"

    with pytest.raises(ValueError, match="not found"):
        builder.extract_changelog_section(sample_changelog, "9.9.9")
    with pytest.raises(ValueError, match="is empty"):
        builder.extract_changelog_section(sample_changelog, "0.0.1")

    rendered = builder.render_installer_script(
        repo_root / "scripts" / "install-windows.ps1",
        tmp_path / "install-windows.ps1",
        python_version="3.14",
        tag="v0.2.0",
        repo="fork-owner/aseprite-mcp",
    )
    rendered_text = rendered.read_text(encoding="utf-8")
    assert '[string]$PythonVersion = "3.14"' in rendered_text
    assert '[string]$Tag = "v0.2.0"' in rendered_text
    assert '[string]$Repo = "fork-owner/aseprite-mcp"' in rendered_text
