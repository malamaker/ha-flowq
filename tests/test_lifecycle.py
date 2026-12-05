"""Lifecycle, diagnostics, the README's entity table, and one end-to-end run."""

from __future__ import annotations

import importlib
import json
import re
from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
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
from custom_components.flowq.diagnostics import async_get_config_entry_diagnostics
from custom_components.flowq.sensor import SENSORS

from . import fixtures as fx
from .conftest import ROOT

IDLE_URL = f"{BASE_URL}{IDLE_PATH}"
ACTIVE_URL = f"{BASE_URL}{ACTIVE_PATH}"


def _mock(aioclient_mock: AiohttpClientMocker, idle: Any, active: Any) -> None:
    aioclient_mock.clear_requests()
    for url, body in ((IDLE_URL, idle), (ACTIVE_URL, active)):
        if isinstance(body, dict) and body and set(body) <= {"status", "exc", "headers"}:
            aioclient_mock.get(url, **body)
        else:
            aioclient_mock.get(url, json=body)


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=fx.KEY_ID,
        title=f"FlowQ ({fx.KEY_ID})",
        data={CONF_API_KEY: fx.API_KEY},
        options={CONF_KNOWN: {}, CONF_PRINTERS: [], CONF_AUTO_ADD: True, CONF_SCAN_INTERVAL: 30},
    )
    entry.add_to_hass(hass)
    return entry


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: int = 30) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


# ── Lifecycle (parent ACs 14, 16) ────────────────────────────────────────────


async def test_unload_stops_polling_and_setup_again_restores(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock, fx.CAPTURE_0916_IDLE, fx.CAPTURE_0916_ACTIVE)
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    aioclient_mock.clear_requests()
    await _tick(hass, freezer, 300)
    assert aioclient_mock.call_count == 0, "no update scheduled after unload"

    _mock(aioclient_mock, fx.CAPTURE_0916_IDLE, fx.CAPTURE_0916_ACTIVE)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.printer_00_status").state == "printing"


async def test_removing_the_entry_deletes_its_store_and_deadline(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, hass_storage: dict[str, Any]
) -> None:
    _mock(aioclient_mock, fx.CAPTURE_0916_IDLE, fx.CAPTURE_0916_ACTIVE)
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    key = f"{DOMAIN}.{entry.entry_id}"
    assert key in hass_storage
    hass.data[DOMAIN][entry.entry_id] = object()  # a deadline left from a 429

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage
    assert entry.entry_id not in hass.data[DOMAIN]


def test_every_platform_sets_parallel_updates() -> None:
    for platform in ("sensor", "binary_sensor", "button"):
        module = importlib.import_module(f"custom_components.flowq.{platform}")
        assert module.PARALLEL_UPDATES == 0, platform


# ── Diagnostics (parent AC 15) ───────────────────────────────────────────────


async def test_diagnostics_give_nothing_away(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock, fx.CAPTURE_0916_IDLE, fx.CAPTURE_0916_ACTIVE)
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(diagnostics)
    secrets = {fx.API_KEY, fx.KEY_ID, fx.API_KEY.split(".", 1)[1], entry.title, entry.entry_id}
    for row in fx.CAPTURE_0916_IDLE["printers"]:
        secrets |= {row["id"], row["name"]}
    for row in fx.CAPTURE_0916_ACTIVE["prints"]:
        secrets |= {row["id"], row["printer_name"], row["file"]}
    leaked = sorted(s for s in secrets if s in text)
    assert leaked == []

    # What stays is useful.
    assert diagnostics["latest_update"]["printers_present"] == 12
    assert diagnostics["latest_update"]["idle_listing_answered"] is True
    assert diagnostics["coordinator"]["remembered_printers"] == 12
    statuses = sorted(p["status"] for p in diagnostics["latest_update"]["printers"])
    assert statuses == ["idle"] + ["printing"] * 11
    assert sum(p["has_file"] for p in diagnostics["latest_update"]["printers"]) == 11


# ── Docs (parent ACs 6, 17, 19) ──────────────────────────────────────────────


def _readme_section(title: str) -> str:
    text = (ROOT / "README.md").read_text()
    start = text.index(f"## {title}\n")
    end = text.find("\n## ", start + 1)
    return text[start : end if end != -1 else None]


def test_readme_entity_table_matches_the_registered_entities() -> None:
    keys = re.findall(r"^\| [^|]+ \| `([a-z_]+)` \|", _readme_section("Entities"), re.M)
    assert sorted(keys) == sorted([d.key for d in SENSORS] + ["api_reachable", "ready"])


@pytest.mark.parametrize(
    ("section", "phrases"),
    [
        (
            "Known limitations",
            [
                "not reachability",
                "No progress percentage",
                "idle",
                "unique",
                "If one is missing, check its state",
                "one page",
                "warns once",
            ],
        ),
        ("How the data updates", ["30 seconds", "300 requests"]),
        ("Removal", ["delete each entry", "Remove"]),
        ("Options", ["15 to 3600"]),
        (
            "A dashboard card per printer",
            ["type: entities", "button.bay_1_ready", "Unknown", "last pressed", "first press"],
        ),
        (
            "The Ready button",
            ["next print", "on by default", "disable", "never retried", "may or may not"],
        ),
    ],
)
def test_readme_says_what_the_user_needs(section: str, phrases: list[str]) -> None:
    body = _readme_section(section)
    for phrase in phrases:
        assert phrase in body, f"{section}: {phrase!r}"


# ── End to end (parent AC 18) ────────────────────────────────────────────────


async def test_end_to_end_setup_status_update_reload_reauth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    idle = [
        {"id": "p-1", "name": "Bay 1", "status": "idle"},
        {"id": "p-2", "name": "Bay 2", "status": "finished"},
        {"id": "p-3", "name": "Bay 3", "status": "idle"},
    ]
    _mock(aioclient_mock, idle, [])

    # Enter a key, untick Bay 3.
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: fx.API_KEY}
    )
    assert result["step_id"] == "select_printers"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PRINTERS: ["p-1", "p-2"], CONF_AUTO_ADD: False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.bay_1_status").state == "idle"
    assert hass.states.get("sensor.bay_2_status").state == "finished"
    assert hass.states.get("sensor.bay_3_status") is None

    # One interval later Bay 1 is printing.
    _mock(
        aioclient_mock,
        idle[1:],
        [
            {
                "id": "j-1",
                "printer_name": "Bay 1",
                "status": "printing",
                "time_left": 900,
                "file": "a.3mf",
            }
        ],
    )
    await _tick(hass, freezer)
    assert hass.states.get("sensor.bay_1_status").state == "printing"
    # 900 s, shown in minutes (story 408620).
    time_left = hass.states.get("sensor.bay_1_time_left")
    assert (time_left.state, time_left.attributes["unit_of_measurement"]) == ("15.0", "min")
    assert hass.states.get("sensor.bay_1_current_file").state == "a.3mf"

    # Reload keeps everything.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bay_1_status").state == "printing"
    assert er.async_get(hass).async_get("sensor.bay_1_status").unique_id == "p-1_status"

    # The key is revoked; reauth with a new one brings the entry back.
    _mock(aioclient_mock, {"status": 401}, {"status": 401})
    await _tick(hass, freezer)
    assert hass.states.get("sensor.bay_1_status").state == "unavailable"
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["context"]["source"] == "reauth"
    _mock(aioclient_mock, idle, [])
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_API_KEY: "newkey.anewsecretvalue12345"}
    )
    assert result["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == "newkey"
    assert hass.states.get("sensor.bay_1_status").state == "idle"
    sent = aioclient_mock.mock_calls[-1][3]["Authorization"]
    assert sent == "Bearer newkey.anewsecretvalue12345", "the reloaded client uses the new key"


async def test_diagnostics_hide_a_status_this_version_does_not_know(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    # A status that is really a name must not reach a file meant for public issues.
    _mock(aioclient_mock, [{"id": "p-secret-id", "name": "Secret Bay", "status": "Secret Bay"}], [])
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    text = json.dumps(await async_get_config_entry_diagnostics(hass, entry))
    assert "Secret Bay" not in text
    assert "p-secret-id" not in text
    assert '"status": "unlisted"' in text
