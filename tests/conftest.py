"""Shared fixtures."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INTEGRATION = ROOT / "custom_components" / "flowq"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load integrations from custom_components/ in every test."""
    return


@pytest.fixture(autouse=True)
def _fresh_paging_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    """The paging warning is once per process; give every test a fresh slate."""
    from custom_components.flowq import api

    monkeypatch.setattr(api, "_WARNED_EXTRA", set())
