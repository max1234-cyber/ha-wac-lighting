"""Runtime models for a WAC ColorScaping installation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .coordinator import WACDataUpdateCoordinator


@dataclass
class WACControllerRuntime:
    """One independently polled physical WAC controller."""

    subentry_id: str | None
    title: str
    data: dict[str, Any]
    identifier: str
    coordinator: WACDataUpdateCoordinator
    device_id: str | None = None


@dataclass
class WACInstallationRuntime:
    """Runtime collection of controllers belonging to one installation."""

    controllers: list[WACControllerRuntime]
