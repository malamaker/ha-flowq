"""The account is named "FlowQ", never by its key; FlowQ paging is reported (story 408621)."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.flowq import api
from custom_components.flowq.api import ACTIVE_PATH, BASE_URL, IDLE_PATH
from custom_components.flowq.config_flow import account_title
from custom_components.flowq.const import (
    CONF_AUTO_ADD,
    CONF_KNOWN,
    CONF_PRINTERS,
    CONF_SCAN_INTERVAL,
    DOMAIN,
)

from . import fixtures as fx

IDLE = [{"id": "p-1", "name": "Bay 1", "status": "idle"}]


def _mock(aioclient_mock: AiohttpClientMocker, idle: Any = IDLE, active: Any = ()) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE_URL}{IDLE_PATH}", json=idle)
    aioclient_mock.get(f"{BASE_URL}{ACTIVE_PATH}", json=list(active))


def _entry(hass: HomeAssistant, title: str, key_id: str = fx.KEY_ID) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=key_id,
        title=title,
        data={CONF_API_KEY: f"{key_id}.secretvalue456789"},
        options={CONF_KNOWN: {}, CONF_PRINTERS: [], CONF_AUTO_ADD: True, CONF_SCAN_INTERVAL: 30},
        version=1,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    return entry


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def test_a_second_account_gets_a_number_not_its_key() -> None:
    assert account_title(set()) == "FlowQ"
    assert account_title({"FlowQ"}) == "FlowQ 2"
    assert account_title({"FlowQ", "FlowQ 2"}) == "FlowQ 3"


async def test_an_entry_named_by_its_key_is_renamed_and_its_device_follows(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass, f"FlowQ ({fx.KEY_ID})")
    # The device an upgraded install already has, under the old name.
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name=f"FlowQ ({fx.KEY_ID})",
    )
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert (entry.title, entry.minor_version) == ("FlowQ", 3)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, entry.entry_id), entry.entry_id
    )
    assert device is not None and device.name == "FlowQ"
    assert fx.KEY_ID not in device.name


async def test_a_title_the_user_chose_is_kept(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass, "My farm")
    await _setup(hass, entry)
    assert (entry.title, entry.minor_version) == ("My farm", 3)


async def test_two_old_accounts_get_distinct_names(hass: HomeAssistant) -> None:
    from custom_components.flowq import async_migrate_entry

    first = _entry(hass, f"FlowQ ({fx.KEY_ID})")
    second = _entry(hass, "FlowQ (otherkey)", key_id="otherkey")
    assert await async_migrate_entry(hass, first)
    assert await async_migrate_entry(hass, second)
    assert {first.title, second.title} == {"FlowQ", "FlowQ 2"}


# ── Paging is detected, not guessed ──────────────────────────────────────────


def test_extra_keys_beside_the_rows_are_reported_once_by_name(
    caplog: pytest.LogCaptureFixture,
) -> None:
    body = {"printers": [{"id": "p"}], "next": "cursor-secret-value", "total": 40}
    with caplog.at_level(logging.WARNING):
        assert api._rows(body, "printers") == [{"id": "p"}]
        api._rows(body, "printers")
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "'next', 'total'" in warnings[0]
    assert "cursor-secret-value" not in caplog.text


@pytest.mark.parametrize("body", [[{"id": "p"}], {"printers": [{"id": "p"}]}])
def test_a_plain_listing_is_silent(body: Any, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        api._rows(body, "printers")
    assert not caplog.records
