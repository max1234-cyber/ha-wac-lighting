"""Shared test configuration."""
from __future__ import annotations

import pytest


pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading custom integrations in Home Assistant tests."""
    yield


import json
from pathlib import Path


@pytest.fixture
def wac_api_response():
    """Load a JSON response fixture for the WAC API mock."""

    def load(name: str):
        fixture_path = Path(__file__).parent / "fixtures" / "wac_api" / name
        return json.loads(fixture_path.read_text(encoding="utf-8"))

    return load
