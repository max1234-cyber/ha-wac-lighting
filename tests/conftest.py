"""Shared test configuration."""
from __future__ import annotations  # noqa: I001

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest


pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading custom integrations in Home Assistant tests."""
    yield


@pytest.fixture
def session():
    """Provide a mock aiohttp session for WAC API tests."""
    value = MagicMock()
    value.post = MagicMock()
    return value


@pytest.fixture
def wac_api_response():
    """Load a JSON response fixture for the WAC API mock."""

    def load(name: str):
        fixture_path = Path(__file__).parent / "fixtures" / "wac_api" / name
        return json.loads(fixture_path.read_text(encoding="utf-8"))

    return load
