"""Forbid Aseprite subprocesses throughout the MCP contract test tier."""

import pytest


@pytest.fixture(autouse=True)
def forbid_aseprite_in_contract(monkeypatch):
    monkeypatch.setenv("ASEPRITE_PATH", "aseprite-forbidden-in-contract-tests")
