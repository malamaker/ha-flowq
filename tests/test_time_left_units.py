"""Time left in minutes, for new entities and, once, for existing ones (story 408620)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.flowq.api import ACTIVE_PATH, BASE_URL, IDLE_PATH
from custom_components.flowq.const import (
    CONF_AUTO_ADD,
    CONF_KNOWN,
    CONF_PRINTERS,
    CONF_SCAN_INTERVAL,
    DOMAIN,
)

from . import fixtures as fx

IDLE = [{"id": "p-1", "name": "Bay 1", "status": "idle"}]
PRINTING = [
    {"id": "j-1", "printer_name": "Bay 1", "status": "printing", "time_left": 12537, "file": "a"}
]
TIME_LEFT = "sensor.bay_1_time_left"


def _mock(aioclient_mock: AiohttpClientMocker, idle: Any, active: Any) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}{IDLE_PATH}", json=idle)
    aioclient_mock.get(f"{BASE_URL}{ACTIVE_PATH}", json=active)


def _entry(hass: HomeAssistant, version: int = 1, minor_version: int = 1) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=fx.KEY_ID,
        title=f"FlowQ ({fx.KEY_ID})",
        data={CONF_API_KEY: fx.API_KEY},
        options={CONF_KNOWN: {}, CONF_PRINTERS: [], CONF_AUTO_ADD: True, CONF_SCAN_INTERVAL: 30},
        version=version,
        minor_version=minor_version,
    )
    entry.add_to_hass(hass)
    return entry


def _register_old(hass: HomeAssistant, entry: MockConfigEntry, key: str = "time_left") -> str:
    """An entity as 0.1.0 registered it: in seconds, with no suggested unit."""
    return (
        er.async_get(hass)
        .async_get_or_create(
            "sensor",
            DOMAIN,
            f"p-1_{key}",
            config_entry=entry,
            suggested_object_id=f"bay_1_{key}",
            unit_of_measurement="s" if key == "time_left" else None,
        )
        .entity_id
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _printing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock, [], PRINTING)
    freezer.tick(timedelta(seconds=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_a_new_entity_shows_whole_minutes(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock, IDLE, [])
    entry = _entry(hass, minor_version=2)
    await _setup(hass, entry)
    await _printing(hass, aioclient_mock, freezer)

    state = hass.states.get(TIME_LEFT)
    assert state.attributes["unit_of_measurement"] == "min"
    assert float(state.state) * 60 == pytest.approx(12537, abs=1)
    options = er.async_get(hass).async_get(TIME_LEFT).options["sensor"]
    assert options["suggested_display_precision"] == 0


async def test_an_existing_entity_in_seconds_moves_to_minutes_once(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock, IDLE, [])
    entry = _entry(hass)
    _register_old(hass, entry)
    status = _register_old(hass, entry, "status")
    await _setup(hass, entry)
    await _printing(hass, aioclient_mock, freezer)

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (1, 2)
    state = hass.states.get(TIME_LEFT)
    assert state.attributes["unit_of_measurement"] == "min"
    assert float(state.state) * 60 == pytest.approx(12537, abs=1)
    # Only Time left is touched.
    assert "sensor.private" not in er.async_get(hass).async_get(status).options


async def test_a_unit_the_user_chose_is_kept(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock, IDLE, [])
    entry = _entry(hass)
    entity_id = _register_old(hass, entry)
    er.async_get(hass).async_update_entity_options(
        entity_id, "sensor", {"unit_of_measurement": "h"}
    )
    await _setup(hass, entry)

    assert hass.states.get(TIME_LEFT).attributes["unit_of_measurement"] == "h"
    assert entry.minor_version == 2


async def test_an_entry_already_migrated_is_not_migrated_again(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """At 1.2 the migration has run; a unit in seconds there is not undone."""
    _mock(aioclient_mock, IDLE, [])
    entry = _entry(hass, minor_version=2)
    _register_old(hass, entry)
    await _setup(hass, entry)

    assert hass.states.get(TIME_LEFT).attributes["unit_of_measurement"] == "s"


async def test_an_entry_from_a_newer_major_version_is_refused(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock, IDLE, [])
    entry = _entry(hass, version=2)
    await _setup(hass, entry)

    assert entry.state is ConfigEntryState.MIGRATION_ERROR
