"""The Ready button, against a mocked FlowQ. Every test counts the ready calls."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN
from homeassistant.components.button import SERVICE_PRESS
from homeassistant.const import ATTR_ENTITY_ID, CONF_API_KEY, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.flowq.api import ACTIVE_PATH, BASE_URL, IDLE_PATH, READY_PATH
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
READY_URL = f"{BASE_URL}{READY_PATH}"
FLEET = [
    {"id": "p-1", "name": "Bay 1", "status": "finished"},
    {"id": "p-2", "name": "Bay 2", "status": "idle"},
]
PRINTING = [{"id": "job-9", "printer_name": "Bay 1", "status": "printing", "time_left": 60}]


def _listings(aioclient_mock: AiohttpClientMocker, idle: Any = FLEET, active: Any = ()) -> None:
    aioclient_mock.clear_requests()
    for url, body in (
        (IDLE_URL, idle),
        (ACTIVE_URL, list(active) if isinstance(active, tuple) else active),
    ):
        if isinstance(body, dict) and body and set(body) <= {"status", "exc"}:
            aioclient_mock.get(url, **body)
        else:
            aioclient_mock.get(url, json=body)


async def _setup(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, **listings: Any
) -> MockConfigEntry:
    _listings(aioclient_mock, **listings)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=fx.KEY_ID,
        title=f"FlowQ ({fx.KEY_ID})",
        data={CONF_API_KEY: fx.API_KEY},
        options={CONF_KNOWN: {}, CONF_PRINTERS: [], CONF_AUTO_ADD: True, CONF_SCAN_INTERVAL: 30},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _ready_calls(aioclient_mock: AiohttpClientMocker) -> list[tuple]:
    return [c for c in aioclient_mock.mock_calls if c[0] == "POST" and str(c[1]) == READY_URL]


async def _press(hass: HomeAssistant, entity_id: str = "button.bay_1_ready") -> None:
    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )


def _press_lines(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "custom_components.flowq.button"]


# ── What a press sends (AC 1) ────────────────────────────────────────────────


async def test_each_button_sends_its_own_idle_id_and_nothing_else(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await _setup(hass, aioclient_mock, idle=fx.CAPTURE_0916_IDLE, active=fx.CAPTURE_0916_ACTIVE)
    buttons = sorted(s.entity_id for s in hass.states.async_all(BUTTON_DOMAIN))
    assert len(buttons) == 12, "one per idle printer; none for an active-only name"
    idle_ids = {row["id"] for row in fx.CAPTURE_0916_IDLE["printers"]}
    aioclient_mock.post(READY_URL, json={"successful_ids": sorted(idle_ids), "failed_ids": []})

    for entity_id in buttons:
        await _press(hass, entity_id)
    calls = _ready_calls(aioclient_mock)
    assert len(calls) == 12
    sent = [c[2]["printer_ids"] for c in calls]
    assert all(len(ids) == 1 for ids in sent)
    assert {ids[0] for ids in sent} == idle_ids
    assert all(c[2] == {"printer_ids": c[2]["printer_ids"]} for c in calls), (
        "nothing else in the body"
    )
    assert all(c[3]["Authorization"] == f"Bearer {fx.API_KEY}" for c in calls)
    registry = er.async_get(hass)
    assert registry.async_get("button.printer_00_ready").unique_id == "idle-00_ready"


async def test_the_button_is_enabled_by_default(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await _setup(hass, aioclient_mock)
    entry = er.async_get(hass).async_get("button.bay_1_ready")
    assert entry.disabled_by is None
    assert hass.states.get("button.bay_1_ready").state != STATE_UNAVAILABLE


# ── Confirmed (ACs 3, 7) ─────────────────────────────────────────────────────


async def test_a_confirmed_press_refreshes_and_logs_once(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    await _setup(hass, aioclient_mock)
    _listings(aioclient_mock, idle=[{**FLEET[0], "status": "ready"}, FLEET[1]])
    aioclient_mock.post(READY_URL, json={"successful_ids": ["p-1"], "failed_ids": []})
    await _press(hass)
    await hass.async_block_till_done()
    assert len(_ready_calls(aioclient_mock)) == 1
    assert hass.states.get("sensor.bay_1_status").state == "ready", "refreshed after the press"
    lines = _press_lines(caplog)
    assert len(lines) == 1
    assert lines[0].levelno == logging.INFO
    assert "Bay 1" in lines[0].getMessage() and "confirmed" in lines[0].getMessage()
    assert "p-1" not in caplog.text
    assert fx.API_KEY not in caplog.text


# ── Every other ending (ACs 2, 4, 7) ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("mock", "key"),
    [
        ({"json": {"successful_ids": [], "failed_ids": ["p-1"]}}, "ready_refused"),
        ({"json": {"successful_ids": ["p-2"], "failed_ids": []}}, "ready_refused"),
        ({"json": {"successful_ids": [], "failed_ids": []}}, "ready_refused"),
        ({"status": 400}, "ready_error_status"),
        ({"status": 404}, "ready_error_status"),
        ({"status": 500}, "ready_error_status"),
        ({"status": 503}, "ready_error_status"),
        ({"json": ["p-1"]}, "ready_unusable_answer"),
        ({"text": "<html>"}, "ready_unusable_answer"),
        ({"json": {"successful_ids": 5, "failed_ids": []}}, "ready_unusable_answer"),
        ({"json": {"successful_ids": "p-1"}}, "ready_unusable_answer"),
        ({"json": {"successful_ids": "", "failed_ids": []}}, "ready_unusable_answer"),
        ({"exc": TimeoutError()}, "ready_no_answer"),
        ({"exc": aiohttp.ClientConnectionError()}, "ready_no_answer"),
        ({"status": 429, "headers": {"Retry-After": "45"}}, "ready_rate_limited"),
        ({"status": 429}, "ready_rate_limited"),
        ({"status": 401}, "ready_auth_failed"),
        ({"status": 403}, "ready_auth_failed"),
    ],
    ids=[
        "failed-ids",
        "other-id-only",
        "neither-list",
        "400",
        "404",
        "500",
        "503",
        "not-an-object",
        "not-json",
        "lists-not-a-list",
        "lists-a-string",
        "lists-empty-string",
        "timeout",
        "connection",
        "429-retry-after",
        "429-bare",
        "401",
        "403",
    ],
)
async def test_each_failure_raises_its_reason_once_with_one_log_line(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: pytest.LogCaptureFixture,
    mock: dict[str, Any],
    key: str,
) -> None:
    await _setup(hass, aioclient_mock)
    aioclient_mock.post(READY_URL, **mock)
    caplog.clear()
    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass)
    assert raised.value.translation_key == key
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_placeholders["printer"] == "Bay 1"
    assert len(_ready_calls(aioclient_mock)) == 1, "one press, one request, no retry"
    lines = _press_lines(caplog)
    assert len(lines) == 1
    assert lines[0].levelno == logging.WARNING
    assert "Bay 1" in lines[0].getMessage()
    message = str(raised.value)
    for secret in (fx.API_KEY, "p-1"):
        assert secret not in message
        assert secret not in caplog.text


async def test_a_429_reports_the_wait_and_holds_polling(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, aioclient_mock)
    aioclient_mock.post(READY_URL, status=429, headers={"Retry-After": "90"})
    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass)
    assert raised.value.translation_placeholders["seconds"] == "90"
    _listings(aioclient_mock)
    freezer.tick(timedelta(seconds=60))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 0, "the account's limit holds polling too"


async def test_an_error_status_names_the_status(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await _setup(hass, aioclient_mock)
    aioclient_mock.post(READY_URL, status=502)
    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass)
    assert raised.value.translation_placeholders["status"] == "502"


async def test_a_refused_key_starts_reauth(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await _setup(hass, aioclient_mock)
    aioclient_mock.post(READY_URL, status=401)
    with pytest.raises(HomeAssistantError):
        await _press(hass)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [(f["context"]["source"], f["context"]["entry_id"]) for f in flows] == [
        ("reauth", entry.entry_id)
    ]


# ── Overlap (AC 5) ───────────────────────────────────────────────────────────


async def test_a_second_press_while_the_first_waits_sends_nothing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await _setup(hass, aioclient_mock)
    release = asyncio.Event()
    entered = asyncio.Event()

    async def slow(method, url, data):
        # Only Bay 1's press is held open; any other answers at once.
        if data == {"printer_ids": ["p-1"]} and not release.is_set():
            entered.set()
            await release.wait()
        return AiohttpClientMockResponse(
            method, url, json={"successful_ids": data["printer_ids"], "failed_ids": []}
        )

    aioclient_mock.post(READY_URL, side_effect=slow)
    first = hass.async_create_task(_press(hass))
    await asyncio.wait_for(entered.wait(), 5)
    with pytest.raises(HomeAssistantError) as raised:
        await asyncio.wait_for(_press(hass), 5)  # without the guard this would wait, not fail
    assert raised.value.translation_key == "ready_in_progress"
    await _press(hass, "button.bay_2_ready")  # another printer is not blocked
    release.set()
    await first
    assert len([c for c in _ready_calls(aioclient_mock) if c[2] == {"printer_ids": ["p-1"]}]) == 1

    await _press(hass)  # once the first has finished, a new press is sent
    assert len([c for c in _ready_calls(aioclient_mock) if c[2] == {"printer_ids": ["p-1"]}]) == 2


async def test_a_failed_press_does_not_leave_the_printer_blocked(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await _setup(hass, aioclient_mock)
    aioclient_mock.post(READY_URL, exc=TimeoutError())
    with pytest.raises(HomeAssistantError):
        await _press(hass)
    aioclient_mock.clear_requests()
    _listings(aioclient_mock)
    aioclient_mock.post(READY_URL, json={"successful_ids": ["p-1"], "failed_ids": []})
    await _press(hass)
    assert len(_ready_calls(aioclient_mock)) == 1


# ── Never second-guesses status (AC 6) ───────────────────────────────────────


async def test_pressable_while_printing_and_unavailable_only_when_flowq_is(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, aioclient_mock, active=PRINTING)
    assert hass.states.get("sensor.bay_1_status").state == "printing"
    aioclient_mock.post(READY_URL, json={"successful_ids": ["p-1"], "failed_ids": []})
    await _press(hass)
    assert len(_ready_calls(aioclient_mock)) == 1

    # Bay 2 is in neither listing now: its sensors go unavailable, its button stays.
    _listings(aioclient_mock, idle=FLEET[:1], active=[])
    freezer.tick(timedelta(seconds=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bay_2_status").state == STATE_UNAVAILABLE
    assert hass.states.get("button.bay_2_ready").state != STATE_UNAVAILABLE

    _listings(aioclient_mock, idle={"status": 500}, active={"status": 500})
    freezer.tick(timedelta(seconds=30))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("button.bay_1_ready").state == STATE_UNAVAILABLE


# ── From the QA review ───────────────────────────────────────────────────────


async def test_a_press_during_a_rate_limit_hold_sends_nothing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await _setup(hass, aioclient_mock)
    aioclient_mock.post(READY_URL, status=429, headers={"Retry-After": "120"})
    with pytest.raises(HomeAssistantError):
        await _press(hass)
    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, "button.bay_2_ready")
    assert raised.value.translation_key == "ready_rate_limited"
    assert int(raised.value.translation_placeholders["seconds"]) > 100
    assert len(_ready_calls(aioclient_mock)) == 1, "nothing sent while held"


async def test_an_unnamed_printer_is_never_named_by_its_id(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, caplog: pytest.LogCaptureFixture
) -> None:
    await _setup(hass, aioclient_mock, idle=[{"id": "p-9", "status": "idle"}])
    (button,) = [s.entity_id for s in hass.states.async_all(BUTTON_DOMAIN)]
    aioclient_mock.post(READY_URL, json={"successful_ids": [], "failed_ids": ["p-9"]})
    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, button)
    assert raised.value.translation_placeholders["printer"] == "this printer"
    assert "p-9" not in " ".join(r.getMessage() for r in _press_lines(caplog))


async def test_a_cancelled_press_does_not_leave_the_printer_blocked(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    await _setup(hass, aioclient_mock)
    entered = asyncio.Event()

    async def hang(method, url, data):
        entered.set()
        await asyncio.Event().wait()

    aioclient_mock.post(READY_URL, side_effect=hang)
    first = hass.async_create_task(_press(hass))
    await asyncio.wait_for(entered.wait(), 5)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    aioclient_mock.clear_requests()
    _listings(aioclient_mock)
    aioclient_mock.post(READY_URL, json={"successful_ids": ["p-1"], "failed_ids": []})
    await asyncio.wait_for(_press(hass), 5)
    assert len(_ready_calls(aioclient_mock)) == 1


async def test_a_waiting_press_survives_a_new_coordinator(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    # A reload builds a new coordinator; the waiting press must still block.
    from custom_components.flowq.coordinator import FlowQCoordinator

    entry = await _setup(hass, aioclient_mock)
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(method, url, data):
        entered.set()
        await release.wait()
        return AiohttpClientMockResponse(
            method, url, json={"successful_ids": ["p-1"], "failed_ids": []}
        )

    aioclient_mock.post(READY_URL, side_effect=held)
    first = hass.async_create_task(_press(hass))
    await asyncio.wait_for(entered.wait(), 5)
    replacement = FlowQCoordinator(hass, entry, entry.runtime_data.client)
    assert "p-1" in replacement.pressing
    release.set()
    await first
    assert "p-1" not in replacement.pressing
    assert len(_ready_calls(aioclient_mock)) == 1


async def test_a_deselected_printer_has_no_button(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = await _setup(hass, aioclient_mock)
    assert hass.states.get("button.bay_2_ready") is not None
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_KNOWN: {"p-1": "Bay 1", "p-2": "Bay 2"},
            CONF_PRINTERS: ["p-1"],
        },
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert er.async_get(hass).async_get("button.bay_2_ready") is None
    assert hass.states.get("button.bay_1_ready") is not None
