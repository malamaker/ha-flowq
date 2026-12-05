"""Coordinator, discovery and entities, against a mocked FlowQ. No network."""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_API_KEY, STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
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

IDLE_URL = f"{BASE_URL}{IDLE_PATH}"
ACTIVE_URL = f"{BASE_URL}{ACTIVE_PATH}"
COORDINATOR_LOGGER = "custom_components.flowq"
HA_COORDINATOR_LOGGER = "custom_components.flowq.coordinator"

FLEET = [
    {"id": "p-1", "name": "Bay 1", "status": "idle"},
    {"id": "p-2", "name": "Bay 2", "status": "finished"},
    {"id": "p-3", "name": "Bay 3", "status": "idle"},
]
PRINTING = [
    {
        "id": "job-7",
        "printer_name": "Bay 2",
        "status": "printing",
        "file": "bracket.3mf",
        "time_left": 2520,
    }
]


def _mock(aioclient_mock: AiohttpClientMocker, idle: Any = FLEET, active: Any = PRINTING) -> None:
    aioclient_mock.clear_requests()
    for url, body in ((IDLE_URL, idle), (ACTIVE_URL, active)):
        # A dict of only mock arguments is a failure to simulate; any other is a body.
        if isinstance(body, dict) and body and set(body) <= {"status", "exc", "headers"}:
            aioclient_mock.get(url, **body)
        else:
            aioclient_mock.get(url, json=body)


def _entry(
    hass: HomeAssistant,
    *,
    known: dict[str, str] | None = None,
    printers: list[str] | None = None,
    auto_add: bool = True,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=fx.KEY_ID,
        title=f"FlowQ ({fx.KEY_ID})",
        data={CONF_API_KEY: fx.API_KEY},
        options={
            CONF_KNOWN: known or {},
            CONF_PRINTERS: printers or [],
            CONF_AUTO_ADD: auto_add,
            CONF_SCAN_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    return entry


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: int = 30) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _printer_devices(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, dr.DeviceEntry]:
    registry = dr.async_get(hass)
    devices = {}
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        (ident,) = (i[1] for i in device.identifiers if i[0] == DOMAIN)
        if ident != entry.entry_id:
            devices[ident] = device
    return devices


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


def _lines(caplog: pytest.LogCaptureFixture, text: str) -> int:
    return sum(
        1
        for r in caplog.records
        if r.name.startswith(COORDINATOR_LOGGER) and text in r.getMessage()
    )


# ── Discovery and identity (parent AC 2) ─────────────────────────────────────


async def test_0916_replay_makes_exactly_the_twelve_idle_printers(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
) -> None:
    caplog.set_level(logging.INFO)
    _mock(aioclient_mock, fx.CAPTURE_0916_IDLE, fx.CAPTURE_0916_ACTIVE)
    entry = _entry(hass)
    await _setup(hass, entry)
    await _tick(hass, freezer)
    await _tick(hass, freezer)

    devices = _printer_devices(hass, entry)
    idle_ids = {row["id"] for row in fx.CAPTURE_0916_IDLE["printers"]}
    assert set(devices) == idle_ids
    assert len(devices) == 12
    active_ids = {row["id"] for row in fx.CAPTURE_0916_ACTIVE["prints"]}
    assert not set(devices) & active_ids
    names = {d.name for d in devices.values()}
    assert not names & set(fx.ACTIVE_ONLY), "an active-only name made a device"
    assert _lines(caplog, "has not listed as idle yet") == 1

    # The 11 printers in both listings take their status from the active row.
    assert _state(hass, "sensor.printer_00_status") == "printing"
    assert _state(hass, "sensor.printer_00_current_file") == "part_00.3mf"
    assert _state(hass, "sensor.printer_11_status") == "idle"
    assert _state(hass, "sensor.printer_11_time_left") == STATE_UNKNOWN


async def test_0817_replay_with_wrapped_bodies(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock, fx.CAPTURE_0817_IDLE, fx.CAPTURE_0817_ACTIVE)
    entry = _entry(hass)
    await _setup(hass, entry)
    assert set(_printer_devices(hass, entry)) == {"printer-a", "printer-b", "printer-c"}
    assert _state(hass, "sensor.printer_a_status") == "printing"
    assert _state(hass, "sensor.printer_a_time_left") == "42.0"  # 2520 s, shown in minutes
    assert _state(hass, "sensor.printer_a_current_file") == "bracket_v3.3mf"
    assert _state(hass, "sensor.printer_b_status") == "finished"
    assert _state(hass, "sensor.printer_c_status") == "stopped"
    assert _state(hass, "sensor.printer_c_current_file") == STATE_UNKNOWN


async def test_documented_bare_arrays(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock, fx.DOCUMENTED_IDLE, fx.DOCUMENTED_ACTIVE)
    entry = _entry(hass)
    await _setup(hass, entry)
    assert len(_printer_devices(hass, entry)) == 12


async def test_a_busy_printer_is_remembered_across_a_restart(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass, known={"p-1": "Bay 1"}, printers=["p-1"])
    await _setup(hass, entry)
    freezer.tick(timedelta(seconds=11))  # past the store's delayed write
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    stored = hass_storage[f"{DOMAIN}.{entry.entry_id}"]["data"]["printers"]
    assert stored == {"p-1": "Bay 1", "p-2": "Bay 2", "p-3": "Bay 3"}

    # After the restart Bay 2 is printing: absent from idle, present by name.
    _mock(aioclient_mock, idle=[FLEET[0]], active=PRINTING)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert "p-2" in _printer_devices(hass, entry)
    assert _state(hass, "sensor.bay_2_status") == "printing"
    assert _state(hass, "sensor.bay_3_status") == STATE_UNAVAILABLE, "in neither listing"
    assert "p-3" in _printer_devices(hass, entry), "unavailable, not deleted"


async def test_a_name_shared_by_two_printers_attaches_no_print(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
) -> None:
    twins = [
        {"id": "t-1", "name": "Twin", "status": "idle"},
        {"id": "t-2", "name": "Twin", "status": "idle"},
    ]
    _mock(aioclient_mock, idle=twins, active=[{"printer_name": "Twin", "status": "printing"}])
    entry = _entry(hass)
    await _setup(hass, entry)
    await _tick(hass, freezer)
    states = {s.state for s in hass.states.async_all("sensor") if s.entity_id.endswith("_status")}
    assert states == {"idle"}
    assert _lines(caplog, "belong to more than one printer") == 1


async def test_the_running_row_wins_over_a_leftover_row(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    rows = [
        {"printer_name": "Bay 1", "status": "idle"},
        {"printer_name": "Bay 1", "status": "paused", "time_left": 90},
    ]
    _mock(aioclient_mock, active=rows)
    await _setup(hass, _entry(hass))
    assert _state(hass, "sensor.bay_1_status") == "paused"
    assert _state(hass, "sensor.bay_1_time_left") == "1.5"  # 90 s in minutes


# ── Entities (parent ACs 3, 11) ──────────────────────────────────────────────


async def test_entity_ids_names_and_unique_ids(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass)
    await _setup(hass, entry)
    registry = er.async_get(hass)
    status = registry.async_get("sensor.bay_3_status")
    assert status is not None
    assert status.unique_id == "p-3_status"
    assert status.has_entity_name
    assert status.translation_key == "status"
    assert hass.states.get("sensor.bay_3_status").attributes["friendly_name"] == "Bay 3 Status"
    assert registry.async_get("sensor.bay_3_time_left").unique_id == "p-3_time_left"
    assert registry.async_get("sensor.bay_3_current_file").unique_id == "p-3_current_file"
    assert hass.states.get("sensor.bay_3_status").attributes["options"] == [
        "preparing", "starting", "printing", "idle", "busy", "ready",
        "attention", "paused", "stopped", "finished", "error",
    ]  # fmt: skip


async def test_unknown_status_reads_unknown_keeps_raw_and_logs_once(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
) -> None:
    _mock(aioclient_mock, idle=[{"id": "p-1", "name": "Bay 1", "status": "calibrating"}], active=[])
    await _setup(hass, _entry(hass))
    await _tick(hass, freezer)
    await _tick(hass, freezer)
    state = hass.states.get("sensor.bay_1_status")
    assert state.state == STATE_UNKNOWN
    assert state.attributes["raw_status"] == "calibrating"
    assert _lines(caplog, "'calibrating'") == 1


@pytest.mark.parametrize("time_left", [-18209, "not-a-number", None])
async def test_unusable_time_left_reads_unknown(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, time_left: Any
) -> None:
    row = {"printer_name": "Bay 1", "status": "printing", "time_left": time_left, "file": None}
    _mock(aioclient_mock, active=[row])
    await _setup(hass, _entry(hass))
    assert _state(hass, "sensor.bay_1_time_left") == STATE_UNKNOWN
    assert _state(hass, "sensor.bay_1_current_file") == STATE_UNKNOWN, "null file reads unknown"
    assert _state(hass, "sensor.bay_1_status") == "printing"


async def test_a_rename_in_flowq_renames_the_device_but_not_a_user_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass)
    await _setup(hass, entry)
    registry = dr.async_get(hass)
    bay1 = _printer_devices(hass, entry)["p-1"]
    registry.async_update_device(_printer_devices(hass, entry)["p-3"].id, name_by_user="Mine")

    renamed = [{**FLEET[0], "name": "Bay One"}, FLEET[1], {**FLEET[2], "name": "Bay Three"}]
    _mock(aioclient_mock, idle=renamed)
    await _tick(hass, freezer)
    assert registry.async_get(bay1.id).name == "Bay One"
    bay3 = _printer_devices(hass, entry)["p-3"]
    assert bay3.name == "Bay Three"
    assert bay3.name_by_user == "Mine"


# ── Polling and failure (parent ACs 4, 10, 12, 13) ───────────────────────────


async def test_active_failing_narrows_the_update_without_carrying_values_forward(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
) -> None:
    _mock(aioclient_mock)
    await _setup(hass, _entry(hass))
    assert _state(hass, "sensor.bay_2_time_left") == "42.0"  # 2520 s in minutes

    _mock(aioclient_mock, active={"status": 500})
    await _tick(hass, freezer)
    await _tick(hass, freezer)
    assert _state(hass, "sensor.bay_2_status") == "finished", "from the idle row"
    assert _state(hass, "sensor.bay_2_time_left") == STATE_UNKNOWN
    assert _state(hass, "sensor.bay_2_current_file") == STATE_UNKNOWN
    assert _state(hass, "binary_sensor.flowq_keyid123_flowq_connection") == STATE_ON
    assert _lines(caplog, "active listing is not answering") == 1

    _mock(aioclient_mock)
    await _tick(hass, freezer)
    assert _state(hass, "sensor.bay_2_time_left") == "42.0"
    assert _lines(caplog, "active listing is answering again") == 1


async def test_idle_failing_keeps_matched_printers_and_drops_the_rest(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock)
    await _setup(hass, _entry(hass))
    _mock(aioclient_mock, idle={"exc": TimeoutError()})
    await _tick(hass, freezer)
    assert _state(hass, "sensor.bay_2_status") == "printing"
    assert _state(hass, "sensor.bay_1_status") == STATE_UNAVAILABLE
    assert _state(hass, "sensor.bay_3_status") == STATE_UNAVAILABLE


async def test_both_failing_makes_printers_unavailable_and_connectivity_off(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock)
    await _setup(hass, _entry(hass))
    assert _state(hass, "binary_sensor.flowq_keyid123_flowq_connection") == STATE_ON
    _mock(aioclient_mock, idle={"status": 503}, active={"exc": TimeoutError()})
    await _tick(hass, freezer)
    for entity_id in ("sensor.bay_1_status", "sensor.bay_2_time_left", "sensor.bay_3_current_file"):
        assert _state(hass, entity_id) == STATE_UNAVAILABLE
    assert _state(hass, "binary_sensor.flowq_keyid123_flowq_connection") == STATE_OFF


async def test_ten_failures_then_recovery_log_one_line_each(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    freezer: FrozenDateTimeFactory,
) -> None:
    _mock(aioclient_mock)
    await _setup(hass, _entry(hass))
    caplog.clear()
    caplog.set_level(logging.INFO)
    _mock(aioclient_mock, idle={"status": 500}, active={"status": 500})
    for _ in range(10):
        await _tick(hass, freezer)
    _mock(aioclient_mock)
    await _tick(hass, freezer)
    lost = [
        r for r in caplog.records if r.name == HA_COORDINATOR_LOGGER and r.levelno >= logging.ERROR
    ]
    back = [
        r
        for r in caplog.records
        if r.name == HA_COORDINATOR_LOGGER and "recovered" in r.getMessage()
    ]
    assert len(lost) == 1
    assert len(back) == 1
    assert _state(hass, "sensor.bay_1_status") == "idle"


async def test_no_request_before_retry_after(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass)
    await _setup(hass, entry)
    _mock(aioclient_mock, idle={"status": 429, "headers": {"Retry-After": "120"}})
    await _tick(hass, freezer)
    assert aioclient_mock.call_count == 1, "the 429, and no active call after it"

    _mock(aioclient_mock)
    await _tick(hass, freezer, 30)
    await _tick(hass, freezer, 30)
    assert aioclient_mock.call_count == 0, "60 s after a Retry-After of 120"
    await entry.runtime_data.async_refresh()
    assert aioclient_mock.call_count == 0, "a manual refresh waits too"

    await _tick(hass, freezer, 61)
    assert aioclient_mock.call_count == 2
    assert _state(hass, "sensor.bay_1_status") == "idle"


async def test_a_429_without_retry_after_waits_one_interval(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass)
    await _setup(hass, entry)
    _mock(aioclient_mock, active={"status": 429})
    await _tick(hass, freezer)
    assert _state(hass, "sensor.bay_1_status") == STATE_UNAVAILABLE
    _mock(aioclient_mock)
    await entry.runtime_data.async_refresh()
    await _tick(hass, freezer, 20)
    assert aioclient_mock.call_count == 0, "nothing before one interval has passed"
    await _tick(hass, freezer, 11)
    assert aioclient_mock.call_count == 2
    assert _state(hass, "sensor.bay_1_status") == "idle"


@pytest.mark.parametrize("status", [401, 403])
async def test_a_refused_key_mid_run_starts_reauth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    status: int,
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass)
    await _setup(hass, entry)
    _mock(aioclient_mock, active={"status": status})
    await _tick(hass, freezer)
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]
    assert flows[0]["context"]["entry_id"] == entry.entry_id


async def test_first_refresh_failure_retries_setup_without_logging(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, caplog: pytest.LogCaptureFixture
) -> None:
    _mock(aioclient_mock, idle={"status": 500}, active={"status": 500})
    entry = _entry(hass)
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not [
        r
        for r in caplog.records
        if r.name.startswith(COORDINATOR_LOGGER) and r.levelno >= logging.WARNING
    ]


async def test_first_refresh_refused_starts_reauth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock, idle={"status": 401})
    entry = _entry(hass)
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert [f["context"]["source"] for f in hass.config_entries.flow.async_progress()] == ["reauth"]


async def test_a_stored_key_that_cannot_be_sent_starts_reauth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, data={CONF_API_KEY: "bad key.x"})
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert aioclient_mock.call_count == 0


async def test_the_interval_comes_from_options(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_SCAN_INTERVAL: 45})
    await _setup(hass, entry)
    assert entry.runtime_data.update_interval == timedelta(seconds=45)


# ── Selection (parent ACs 8, 20) ─────────────────────────────────────────────


async def test_unticked_printers_get_no_device(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass, known={p["id"]: p["name"] for p in FLEET}, printers=["p-1"])
    await _setup(hass, entry)
    assert set(_printer_devices(hass, entry)) == {"p-1"}
    assert hass.states.get("sensor.bay_2_status") is None


async def test_unticking_in_options_removes_and_reticking_restores(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    known = {p["id"]: p["name"] for p in FLEET}
    entry = _entry(hass, known=known, printers=list(known))
    await _setup(hass, entry)
    registry = er.async_get(hass)
    assert registry.async_get("sensor.bay_2_status") is not None

    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PRINTERS: ["p-1", "p-3"]}
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert "p-2" not in _printer_devices(hass, entry)
    assert registry.async_get("sensor.bay_2_status") is None

    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PRINTERS: list(known)}
    )
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    restored = registry.async_get("sensor.bay_2_status")
    assert restored is not None
    assert restored.unique_id == "p-2_status"


async def test_auto_add_on_adds_a_new_printer_without_a_reload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock, idle=FLEET[:1], active=[])
    entry = _entry(hass, known={"p-1": "Bay 1"}, printers=["p-1"])
    await _setup(hass, entry)
    _mock(aioclient_mock, idle=FLEET, active=[])
    await _tick(hass, freezer)
    assert set(_printer_devices(hass, entry)) == {"p-1", "p-2", "p-3"}
    assert _state(hass, "sensor.bay_3_status") == "idle"


async def test_auto_add_off_leaves_a_new_printer_out(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock, idle=FLEET[:1], active=[])
    entry = _entry(hass, known={"p-1": "Bay 1"}, printers=["p-1"], auto_add=False)
    await _setup(hass, entry)
    _mock(aioclient_mock, idle=FLEET, active=[])
    await _tick(hass, freezer)
    assert set(_printer_devices(hass, entry)) == {"p-1"}
    assert set(entry.runtime_data.known) == {"p-1", "p-2", "p-3"}, "remembered, not added"


async def test_options_offer_printers_the_running_entry_has_seen(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass, known={"p-1": "Bay 1"}, printers=["p-1"])
    await _setup(hass, entry)
    _mock(aioclient_mock, idle={"status": 500})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    offered = {o["value"] for o in result["data_schema"].schema[CONF_PRINTERS].config["options"]}
    assert offered == {"p-1", "p-2", "p-3"}


# ── Account device (parent AC 12) and lifecycle ──────────────────────────────


async def test_account_device_and_connectivity_sensor(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass)
    await _setup(hass, entry)
    registry = dr.async_get(hass)
    (account,) = registry.async_get_devices(
        identifiers={(DOMAIN, entry.entry_id)}, config_entry_id=entry.entry_id
    )
    assert account.entry_type is dr.DeviceEntryType.SERVICE
    assert all(d.via_device_id == account.id for d in _printer_devices(hass, entry).values())
    reachable = er.async_get(hass).async_get("binary_sensor.flowq_keyid123_flowq_connection")
    assert reachable.entity_category is er.EntityCategory.DIAGNOSTIC
    assert reachable.unique_id == f"{entry.entry_id}_api_reachable"


async def test_unload_and_setup_again(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass)
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert _state(hass, "sensor.bay_1_status") == STATE_UNAVAILABLE
    await _setup(hass, entry)
    assert _state(hass, "sensor.bay_1_status") == "idle"


def test_every_entity_status_and_exception_has_a_string() -> None:
    import json

    from custom_components.flowq.const import STATUS_OPTIONS
    from custom_components.flowq.sensor import SENSORS

    from .conftest import INTEGRATION

    strings = json.loads((INTEGRATION / "strings.json").read_text())
    sensors = strings["entity"]["sensor"]
    assert set(sensors) == {d.translation_key for d in SENSORS}
    assert set(sensors["status"]["state"]) == set(STATUS_OPTIONS)
    assert set(strings["entity"]["binary_sensor"]) == {"api_reachable"}
    assert set(strings["entity"]["button"]) == {"ready"}
    source = "".join((INTEGRATION / f).read_text() for f in ("coordinator.py", "__init__.py"))
    used = set(re.findall(r'translation_key="([a-z_]+)"', source))
    # The button passes its keys through a helper, as the first argument.
    button = (INTEGRATION / "button.py").read_text()
    used |= set(re.findall(r'self\._fail\(\s*"([a-z_]+)"', button))
    assert used == set(strings["exceptions"])


# ── From the QA review ───────────────────────────────────────────────────────


async def test_a_429_at_setup_holds_every_setup_retry_until_retry_after(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    _mock(aioclient_mock, idle={"status": 429, "headers": {"Retry-After": "300"}})
    entry = _entry(hass)
    await _setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert aioclient_mock.call_count == 1

    _mock(aioclient_mock)
    for _ in range(12):  # setup retries back off from 5 s; 240 s in all
        await _tick(hass, freezer, 20)
    assert aioclient_mock.call_count == 0
    assert entry.state is ConfigEntryState.SETUP_RETRY

    for _ in range(9):
        await _tick(hass, freezer, 20)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED
    assert _state(hass, "sensor.bay_1_status") == "idle"


async def test_no_deprecated_device_link(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, caplog: pytest.LogCaptureFixture
) -> None:
    _mock(aioclient_mock)
    await _setup(hass, _entry(hass))
    assert "via_device" not in caplog.text
    assert "Detected code" not in caplog.text


async def test_unload_writes_new_printers_at_once(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, hass_storage: dict[str, Any]
) -> None:
    _mock(aioclient_mock)
    entry = _entry(hass, known={"p-1": "Bay 1"}, printers=["p-1"])
    await _setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    stored = hass_storage[f"{DOMAIN}.{entry.entry_id}"]["data"]["printers"]
    assert set(stored) == {"p-1", "p-2", "p-3"}


async def test_only_a_printer_flowq_no_longer_lists_can_be_deleted(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    from custom_components.flowq import async_remove_config_entry_device

    _mock(aioclient_mock)
    known = {p["id"]: p["name"] for p in FLEET}
    entry = _entry(hass, known=known, printers=list(known))
    await _setup(hass, entry)
    registry = dr.async_get(hass)
    devices = _printer_devices(hass, entry)
    (account,) = registry.async_get_devices(
        identifiers={(DOMAIN, entry.entry_id)}, config_entry_id=entry.entry_id
    )
    assert not await async_remove_config_entry_device(hass, entry, devices["p-3"])
    assert not await async_remove_config_entry_device(hass, entry, account)

    _mock(aioclient_mock, idle=FLEET[:2], active=[])  # Bay 3 retired
    await _tick(hass, freezer)
    assert await async_remove_config_entry_device(hass, entry, devices["p-3"])
    registry.async_remove_device(devices["p-3"].id)  # what Home Assistant does on true
    assert "p-3" not in entry.options[CONF_KNOWN]
    assert "p-3" not in entry.options[CONF_PRINTERS]

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert "p-3" not in _printer_devices(hass, entry), "still gone after a reload"
    assert "p-3" not in entry.runtime_data.known

    # A new printer reusing the retired name now gets its prints.
    _mock(
        aioclient_mock,
        idle=[*FLEET[:2], {"id": "p-9", "name": "Bay 3", "status": "idle"}],
        active=[],
    )
    await _tick(hass, freezer)
    _mock(aioclient_mock, idle=FLEET[:2], active=[{"printer_name": "Bay 3", "status": "printing"}])
    await _tick(hass, freezer)
    assert entry.runtime_data.data.printers["p-9"].status == "printing"


async def test_deleting_is_refused_while_the_entry_is_not_running_or_a_listing_failed(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    from custom_components.flowq import async_remove_config_entry_device

    _mock(aioclient_mock)
    known = {p["id"]: p["name"] for p in FLEET}
    entry = _entry(hass, known=known, printers=list(known))
    await _setup(hass, entry)
    bay1 = _printer_devices(hass, entry)["p-1"]

    _mock(aioclient_mock, idle={"status": 500})  # Bay 1 absent only because idle failed
    await _tick(hass, freezer)
    assert "p-1" not in entry.runtime_data.data.printers
    assert not await async_remove_config_entry_device(hass, entry, bay1)

    _mock(aioclient_mock, idle={"status": 500}, active={"status": 500})
    await _tick(hass, freezer)
    assert not await async_remove_config_entry_device(hass, entry, bay1)

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert not await async_remove_config_entry_device(hass, entry, bay1)


async def test_a_deleted_printer_returning_under_auto_add_gets_entities_without_a_reload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    from custom_components.flowq import async_remove_config_entry_device

    _mock(aioclient_mock)
    known = {p["id"]: p["name"] for p in FLEET}
    entry = _entry(hass, known=known, printers=list(known))
    await _setup(hass, entry)
    registry = dr.async_get(hass)
    bay3 = _printer_devices(hass, entry)["p-3"]
    _mock(aioclient_mock, idle=FLEET[:2], active=[])
    await _tick(hass, freezer)
    assert await async_remove_config_entry_device(hass, entry, bay3)
    registry.async_remove_device(bay3.id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bay_3_status") is None

    _mock(aioclient_mock, idle=FLEET, active=[])
    await _tick(hass, freezer)
    assert "p-3" in _printer_devices(hass, entry)
    assert _state(hass, "sensor.bay_3_status") == "idle"
