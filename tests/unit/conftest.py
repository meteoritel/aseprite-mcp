"""Forbid Aseprite subprocesses throughout the unit test tier."""

import pytest


@pytest.fixture(autouse=True)
def forbid_aseprite_in_unit(monkeypatch):
    monkeypatch.setenv("ASEPRITE_PATH", "aseprite-forbidden-in-unit-tests")
