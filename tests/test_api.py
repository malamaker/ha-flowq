"""The FlowQ client against recorded and failing responses. No network."""

from __future__ import annotations

import logging

import aiohttp
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.flowq.api import (
    ACTIVE_PATH,
    BASE_URL,
    IDLE_PATH,
    READY_PATH,
    FlowQAuthError,
    FlowQClient,
    FlowQConnectionError,
    FlowQError,
    FlowQRateLimitError,
    key_id,
)

from . import fixtures as fx

IDLE_URL = f"{BASE_URL}{IDLE_PATH}"
ACTIVE_URL = f"{BASE_URL}{ACTIVE_PATH}"
READY_URL = f"{BASE_URL}{READY_PATH}"


def _client(hass: HomeAssistant) -> FlowQClient:
    return FlowQClient(async_get_clientsession(hass), fx.API_KEY)


# ── The recorded fixtures stay what they claim to be ────────────────────────


def test_0916_fixture_keeps_its_measured_shape() -> None:
    idle = fx.CAPTURE_0916_IDLE["printers"]
    active = fx.CAPTURE_0916_ACTIVE["prints"]
    idle_ids = {r["id"] for r in idle}
    active_ids = {r["id"] for r in active}
    idle_names = {r["name"] for r in idle}
    active_names = {r["printer_name"] for r in active}
    assert (len(idle), len(active)) == (12, 18)
    assert len(idle_ids | active_ids) == 30
    assert not idle_ids & active_ids
    assert len(idle_names | active_names) == 19
    assert len(idle_names & active_names) == 11
    assert all(set(r) == {"id", "name", "status"} for r in idle)
    assert all(set(r) == {"id", "printer_name", "status", "file", "time_left"} for r in active)


# ── Reads ────────────────────────────────────────────────────────────────────


async def test_request_carries_the_key_as_a_bearer_token(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(IDLE_URL, json=[])
    await _client(hass).idle_printers()
    headers = aioclient_mock.mock_calls[0][3]
    assert headers["Authorization"] == f"Bearer {fx.API_KEY}"


@pytest.mark.parametrize(
    "body", [fx.CAPTURE_0817_IDLE, fx.CAPTURE_0916_IDLE, fx.DOCUMENTED_IDLE], ids=str
)
async def test_idle_listing_in_every_recorded_envelope(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, body
) -> None:
    aioclient_mock.get(IDLE_URL, json=body)
    printers = await _client(hass).idle_printers()
    rows = body["printers"] if isinstance(body, dict) else body
    assert [(p.id, p.name, p.status) for p in printers] == [
        (r["id"], r["name"], r["status"]) for r in rows
    ]


async def test_idle_listing_keeps_finished_and_stopped(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(IDLE_URL, json=fx.CAPTURE_0817_IDLE)
    statuses = [p.status for p in await _client(hass).idle_printers()]
    assert statuses == ["idle", "finished", "stopped"]


async def test_active_listing_0916_ids_are_job_ids(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(ACTIVE_URL, json=fx.CAPTURE_0916_ACTIVE)
    prints = await _client(hass).active_prints()
    assert len(prints) == 18
    assert {p.job_id for p in prints} == {r["id"] for r in fx.CAPTURE_0916_ACTIVE["prints"]}
    assert all(p.printer_name for p in prints)


async def test_active_listing_documented_bare_array(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(ACTIVE_URL, json=fx.DOCUMENTED_ACTIVE)
    assert len(await _client(hass).active_prints()) == 18


async def test_active_listing_0817_oddities(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    # Replayed as recorded, plus one added paused row (see fixtures): these rows
    # carried printer_id and no id of their own.
    aioclient_mock.get(ACTIVE_URL, json=fx.CAPTURE_0817_ACTIVE)
    prints = await _client(hass).active_prints()
    assert len(prints) == len(fx.CAPTURE_0817_ACTIVE["prints"])
    by_name = {p.printer_name: p for p in prints}
    assert all(p.job_id is None for p in prints), "printer_id is never promoted to a job id"
    assert by_name["Printer A"].printer_id == "printer-a"
    assert by_name["Printer A"].time_left == 2520
    assert by_name["Printer A"].file == "bracket_v3.3mf"
    assert by_name["Printer D"].time_left is None, "negative time_left is not a countdown"
    assert by_name["Printer E"].status == "idle", "idle in the active listing is kept"
    assert by_name["Printer E"].time_left is None
    assert by_name["Printer F"].file is None, "null file while printing reads unknown"
    assert by_name["Printer F"].status == "printing"
    assert by_name["Printer G"].status == "paused", "paused in the active listing is kept"


async def test_active_rows_need_an_id_or_a_printer_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        ACTIVE_URL,
        json=[
            {"status": "printing"},
            {"printer_id": "p-only", "status": "printing"},
            {"id": "job-1", "status": "printing"},
            {"printer_name": "Named", "status": "printing"},
        ],
    )
    prints = await _client(hass).active_prints()
    assert [(p.job_id, p.printer_name) for p in prints] == [("job-1", None), (None, "Named")]


@pytest.mark.parametrize(
    "raw", [None, "not-a-number", "120", True, -1, {"s": 1}, float("nan"), float("inf")]
)
async def test_unusable_time_left_reads_none(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, raw
) -> None:
    aioclient_mock.get(
        ACTIVE_URL, json=[{"id": "j", "printer_name": "P", "status": "printing", "time_left": raw}]
    )
    assert (await _client(hass).active_prints())[0].time_left is None


@pytest.mark.parametrize("body", [[], {"printers": []}], ids=["bare", "wrapped"])
async def test_empty_fleet(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, body) -> None:
    aioclient_mock.get(IDLE_URL, json=body)
    assert await _client(hass).idle_printers() == []


async def test_non_object_rows_and_rows_without_ids_are_skipped(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        IDLE_URL,
        json=[
            "junk",
            3,
            None,
            {"name": "no id"},
            {"id": " ", "name": "blank id"},
            {"id": "p1", "name": "Keep", "status": None},
        ],
    )
    printers = await _client(hass).idle_printers()
    assert [(p.id, p.name, p.status) for p in printers] == [("p1", "Keep", None)]


# ── Failures ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("status", [401, 403])
async def test_refused_key_is_an_auth_error(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, status
) -> None:
    aioclient_mock.get(IDLE_URL, status=status, json={"detail": "nope"})
    with pytest.raises(FlowQAuthError) as err:
        await _client(hass).idle_printers()
    assert err.value.status == status


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("120", 120.0),
        ("0", 0.0),
        ("-5", None),
        ("Wed, 21 Oct 2026 07:28:00 GMT", None),
        (None, None),
    ],
)
async def test_429_reports_numeric_retry_after_only(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, header, expected
) -> None:
    headers = {"Retry-After": header} if header is not None else {}
    aioclient_mock.get(IDLE_URL, status=429, headers=headers)
    with pytest.raises(FlowQRateLimitError) as err:
        await _client(hass).idle_printers()
    assert err.value.retry_after == expected
    assert isinstance(err.value, FlowQConnectionError), "a 429 is worth asking again"


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_server_errors_are_connection_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, status
) -> None:
    aioclient_mock.get(IDLE_URL, status=status)
    with pytest.raises(FlowQConnectionError) as err:
        await _client(hass).idle_printers()
    assert err.value.status == status


@pytest.mark.parametrize("status", [400, 404, 418])
async def test_other_client_errors_are_plain_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, status
) -> None:
    aioclient_mock.get(IDLE_URL, status=status)
    with pytest.raises(FlowQError) as err:
        await _client(hass).idle_printers()
    assert not isinstance(err.value, (FlowQAuthError, FlowQConnectionError))


@pytest.mark.parametrize(
    "exc", [TimeoutError(), aiohttp.ClientConnectionError(), aiohttp.ClientPayloadError()]
)
async def test_transport_failures_are_connection_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, exc
) -> None:
    aioclient_mock.get(IDLE_URL, exc=exc)
    with pytest.raises(FlowQConnectionError):
        await _client(hass).idle_printers()


@pytest.mark.parametrize("text", ["<html>gateway</html>", "{not json", ""])
async def test_body_that_is_not_json(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, text
) -> None:
    aioclient_mock.get(IDLE_URL, text=text)
    with pytest.raises(FlowQConnectionError):
        await _client(hass).idle_printers()


@pytest.mark.parametrize(
    "body", ["pong", 42, None, {"printers": "many"}, {}, {"detail": "maintenance"}]
)
async def test_json_that_is_not_a_listing(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, body
) -> None:
    aioclient_mock.get(IDLE_URL, json=body)
    with pytest.raises(FlowQConnectionError):
        await _client(hass).idle_printers()


async def test_one_listing_failing_does_not_affect_the_other(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(IDLE_URL, status=503)
    aioclient_mock.get(ACTIVE_URL, json=fx.CAPTURE_0916_ACTIVE)
    client = _client(hass)
    with pytest.raises(FlowQConnectionError):
        await client.idle_printers()
    assert len(await client.active_prints()) == 18


# ── The key never leaks ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "mock",
    [
        {"status": 401},
        {"status": 429, "headers": {"Retry-After": "5"}},
        {"status": 500},
        {"status": 404},
        {"exc": TimeoutError()},
        {"exc": aiohttp.ClientConnectionError(f"boom Bearer {fx.API_KEY}")},
        {"text": "not json"},
    ],
    ids=["401", "429", "500", "404", "timeout", "conn-error-carrying-key", "non-json"],
)
async def test_key_absent_from_errors_and_logs(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, caplog, mock
) -> None:
    caplog.set_level(logging.DEBUG)
    aioclient_mock.get(IDLE_URL, **mock)
    client = _client(hass)
    with pytest.raises(FlowQError) as err:
        await client.idle_printers()
    secret = fx.API_KEY.split(".", 1)[1]
    for text in (str(err.value), repr(err.value), caplog.text, repr(client)):
        assert secret not in text
    # No library error is attached: aiohttp's carry the request headers.
    assert err.value.__cause__ is None
    assert err.value.__context__ is None


def test_key_id_is_the_public_half() -> None:
    assert key_id(fx.API_KEY) == fx.KEY_ID
    assert key_id("  abc.def.ghi") == "abc"
    assert key_id("nodotsecret") == "", "a key with no public half yields nothing"


async def test_repr_of_a_malformed_key_shows_none_of_it(hass: HomeAssistant) -> None:
    client = FlowQClient(async_get_clientsession(hass), "nodotsecret")
    assert "nodotsecret" not in repr(client)


@pytest.mark.parametrize("key", ["", "   ", "abc.def\nghi", "abc.d\x00ef", "abc.de f"])
async def test_unusable_keys_are_refused_before_any_request(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, key
) -> None:
    with pytest.raises(FlowQAuthError) as err:
        FlowQClient(async_get_clientsession(hass), key)
    assert key.strip() not in str(err.value) or not key.strip()
    assert aioclient_mock.call_count == 0


# ── Ready ────────────────────────────────────────────────────────────────────


async def test_mark_ready_posts_ids_and_reads_the_result(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(READY_URL, json={"successful_ids": ["p1"], "failed_ids": ["p2"]})
    result = await _client(hass).mark_ready(["p1", "p2", "p3"])
    assert aioclient_mock.mock_calls[0][2] == {"printer_ids": ["p1", "p2", "p3"]}
    assert result.successful == ("p1",)
    assert result.failed == ("p2", "p3"), "an id in neither list counts as failed"


@pytest.mark.parametrize("body", [["p1"], "ok"])
async def test_mark_ready_with_an_unusable_answer(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, body
) -> None:
    aioclient_mock.post(READY_URL, json=body)
    with pytest.raises(FlowQConnectionError):
        await _client(hass).mark_ready(["p1"])


@pytest.mark.parametrize("path", ["idle", "ready"])
async def test_a_json_null_body_is_unusable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, path
) -> None:
    # Real aiohttp returns None for a "null" body; the HA mock's json= cannot
    # express that, so the body is given as text.
    if path == "idle":
        aioclient_mock.get(IDLE_URL, text="null")
        call = _client(hass).idle_printers()
    else:
        aioclient_mock.post(READY_URL, text="null")
        call = _client(hass).mark_ready(["p1"])
    with pytest.raises(FlowQConnectionError):
        await call
