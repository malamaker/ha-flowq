"""Config, reauth and options flows, against a mocked FlowQ. No network."""

from __future__ import annotations

import json
import logging
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry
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
from .conftest import INTEGRATION

IDLE_URL = f"{BASE_URL}{IDLE_PATH}"
ACTIVE_URL = f"{BASE_URL}{ACTIVE_PATH}"

IDLE = [
    {"id": "p-a", "name": "Bay 1", "status": "idle"},
    {"id": "p-b", "name": "Bay 2", "status": "finished"},
    {"id": "p-c", "name": "Bay 3", "status": "idle"},
]
ACTIVE = [{"id": "job-9", "printer_name": "Bay 4", "status": "printing", "time_left": 60}]
OTHER_KEY = "otherkey.anothersecretvalue1234"


@pytest.fixture(autouse=True)
def no_entry_setup():
    """Flows are tested without setting the entry up."""
    with patch("custom_components.flowq.async_setup_entry", return_value=True) as setup:
        yield setup


def _mock_account(aioclient_mock: AiohttpClientMocker, idle=IDLE, active=ACTIVE) -> None:
    aioclient_mock.get(IDLE_URL, json=idle)
    aioclient_mock.get(ACTIVE_URL, json=active)


async def _start(hass: HomeAssistant):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})


# ── Setup ────────────────────────────────────────────────────────────────────


async def test_full_setup_with_all_printers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, no_entry_setup
) -> None:
    _mock_account(aioclient_mock)
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: f"  {fx.API_KEY}  "}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "select_printers"
    assert result["description_placeholders"] == {"count": "3"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PRINTERS: ["p-a", "p-b", "p-c"], CONF_AUTO_ADD: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id == fx.KEY_ID
    assert entry.title == "FlowQ"  # never the key id (story 408621)
    assert entry.data == {CONF_API_KEY: fx.API_KEY}
    assert entry.options == {
        CONF_KNOWN: {"p-a": "Bay 1", "p-b": "Bay 2", "p-c": "Bay 3"},
        CONF_PRINTERS: ["p-a", "p-b", "p-c"],
        CONF_AUTO_ADD: True,
        CONF_SCAN_INTERVAL: 30,
    }
    assert len(no_entry_setup.mock_calls) == 1


async def test_setup_proves_the_key_with_a_listing_call(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock_account(aioclient_mock)
    result = await _start(hass)
    await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: fx.API_KEY})
    first = aioclient_mock.mock_calls[0]
    assert str(first[1]) == IDLE_URL
    assert first[3]["Authorization"] == f"Bearer {fx.API_KEY}"


async def test_unticked_printers_are_known_but_not_selected(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock_account(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: fx.API_KEY}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PRINTERS: ["p-b"], CONF_AUTO_ADD: False}
    )
    options = result["result"].options
    assert options[CONF_PRINTERS] == ["p-b"]
    assert set(options[CONF_KNOWN]) == {"p-a", "p-b", "p-c"}
    assert options[CONF_AUTO_ADD] is False


async def test_empty_fleet_still_creates_an_entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock_account(aioclient_mock, idle=[], active=[])
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: fx.API_KEY}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].options[CONF_KNOWN] == {}
    assert result["result"].options[CONF_AUTO_ADD] is True


async def test_repeated_names_are_told_apart_in_the_picker(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock_account(
        aioclient_mock,
        idle=[
            {"id": "aaaaaaaa-1", "name": "Twin", "status": "idle"},
            {"id": "bbbbbbbb-2", "name": "Twin", "status": "idle"},
            {"id": "cccccccc-3", "name": "Solo", "status": "idle"},
        ],
    )
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: fx.API_KEY}
    )
    selector = result["data_schema"].schema[CONF_PRINTERS]
    labels = sorted(o["label"] for o in selector.config["options"])
    assert labels == ["Solo", "Twin (aaaaaaaa)", "Twin (bbbbbbbb)"]


@pytest.mark.parametrize(
    ("mock", "error"),
    [
        ({"status": 401}, "invalid_auth"),
        ({"status": 403}, "invalid_auth"),
        ({"exc": TimeoutError()}, "cannot_connect"),
        ({"exc": aiohttp.ClientConnectionError()}, "cannot_connect"),
        ({"status": 429, "headers": {"Retry-After": "30"}}, "cannot_connect"),
        ({"status": 500}, "cannot_connect"),
        ({"status": 503}, "cannot_connect"),
        ({"text": "<html>not json</html>"}, "cannot_connect"),
        ({"status": 404}, "unknown"),
    ],
    ids=["401", "403", "timeout", "conn", "429", "500", "503", "non-json", "404"],
)
async def test_each_failure_shows_its_error_and_recovers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock, error
) -> None:
    aioclient_mock.get(IDLE_URL, **mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: fx.API_KEY}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": error}
    assert not hass.config_entries.async_entries(DOMAIN), "nothing stored on failure"

    aioclient_mock.clear_requests()
    _mock_account(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: fx.API_KEY}
    )
    assert result["step_id"] == "select_printers"


@pytest.mark.parametrize("key", ["nodotsecret", ".secretonly", "has space.secret", "abc.de\x00f"])
async def test_malformed_keys_are_invalid_auth_without_a_request(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, key
) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: key})
    assert result["errors"] == {"base": "invalid_auth"}
    assert aioclient_mock.call_count == 0


async def test_unexpected_exception_is_unknown(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    result = await _start(hass)
    with patch(
        "custom_components.flowq.config_flow.FlowQClient.idle_printers",
        side_effect=RuntimeError("boom"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: fx.API_KEY}
        )
    assert result["errors"] == {"base": "unknown"}


async def test_active_listing_failure_does_not_block_setup(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(IDLE_URL, json=IDLE)
    aioclient_mock.get(ACTIVE_URL, status=500)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: fx.API_KEY}
    )
    assert result["step_id"] == "select_printers"


async def test_same_key_twice_aborts(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    MockConfigEntry(
        domain=DOMAIN, unique_id=fx.KEY_ID, data={CONF_API_KEY: fx.API_KEY}
    ).add_to_hass(hass)
    _mock_account(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: fx.API_KEY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    "mock",
    [{"status": 401}, {"exc": aiohttp.ClientConnectionError(f"x {fx.API_KEY}")}, {"status": 404}],
    ids=["401", "conn-error-carrying-key", "404"],
)
async def test_key_never_logged(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, caplog, mock
) -> None:
    caplog.set_level(logging.DEBUG)
    aioclient_mock.get(IDLE_URL, **mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: fx.API_KEY}
    )
    assert fx.API_KEY.split(".", 1)[1] not in caplog.text
    assert fx.API_KEY.split(".", 1)[1] not in json.dumps(result, default=str)


# ── Reauth ───────────────────────────────────────────────────────────────────


def _entry(hass: HomeAssistant, known: dict[str, str] | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=fx.KEY_ID,
        title=f"FlowQ ({fx.KEY_ID})",
        data={CONF_API_KEY: fx.API_KEY},
        options={
            CONF_KNOWN: known if known is not None else {"p-a": "Bay 1", "p-b": "Bay 2"},
            CONF_PRINTERS: ["p-a"],
            CONF_AUTO_ADD: True,
            CONF_SCAN_INTERVAL: 30,
        },
    )
    entry.add_to_hass(hass)
    return entry


async def test_reauth_replaces_the_key_and_unique_id(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    _mock_account(aioclient_mock)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_API_KEY] == OTHER_KEY
    assert entry.unique_id == "otherkey"
    assert entry.options[CONF_PRINTERS] == ["p-a"], "options survive reauth"


async def test_reauth_accepts_a_key_that_sees_a_known_printer_only_while_busy(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass, known={"p-z": "Bay 4"})
    _mock_account(aioclient_mock)  # Bay 4 is printing: not idle, but in the active listing
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["reason"] == "reauth_successful"


async def test_reauth_refuses_a_different_account(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass, known={"p-x": "Elsewhere 1"})
    _mock_account(aioclient_mock)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert entry.data[CONF_API_KEY] == fx.API_KEY, "the old key stays"


async def test_reauth_of_an_entry_with_no_known_printers_accepts_any_valid_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass, known={})
    _mock_account(aioclient_mock)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["reason"] == "reauth_successful"


@pytest.mark.parametrize(
    ("mock", "error"),
    [
        ({"status": 401}, "invalid_auth"),
        ({"status": 500}, "cannot_connect"),
        ({"status": 404}, "unknown"),
    ],
)
async def test_reauth_errors_then_recovers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock, error
) -> None:
    entry = _entry(hass)
    aioclient_mock.get(IDLE_URL, **mock)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["errors"] == {"base": error}
    aioclient_mock.clear_requests()
    _mock_account(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["reason"] == "reauth_successful"


async def test_reauth_unexpected_exception_is_unknown(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    result = await entry.start_reauth_flow(hass)
    with patch(
        "custom_components.flowq.config_flow.FlowQClient.idle_printers",
        side_effect=RuntimeError("boom"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: OTHER_KEY}
        )
    assert result["errors"] == {"base": "unknown"}


# ── Options ──────────────────────────────────────────────────────────────────


async def test_options_change_selection_auto_add_and_interval(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    aioclient_mock.get(IDLE_URL, json=IDLE)  # p-c is new since setup
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    schema = result["data_schema"].schema
    offered = {o["value"] for o in schema[CONF_PRINTERS].config["options"]}
    assert offered == {"p-a", "p-b", "p-c"}
    default = next(k for k in schema if k == CONF_PRINTERS).default()
    assert sorted(default) == ["p-a", "p-c"], "selected stays, new is on with auto-add"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_PRINTERS: ["p-b"], CONF_AUTO_ADD: False, CONF_SCAN_INTERVAL: 60.0},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {
        CONF_KNOWN: {"p-a": "Bay 1", "p-b": "Bay 2", "p-c": "Bay 3"},
        CONF_PRINTERS: ["p-b"],
        CONF_AUTO_ADD: False,
        CONF_SCAN_INTERVAL: 60,
    }


async def test_options_with_auto_add_off_leave_new_printers_unticked(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_AUTO_ADD: False})
    await hass.config_entries.async_setup(entry.entry_id)
    aioclient_mock.get(IDLE_URL, json=IDLE)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    default = next(k for k in result["data_schema"].schema if k == CONF_PRINTERS).default()
    assert default == ["p-a"]


async def test_options_still_open_when_flowq_is_unreachable(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    aioclient_mock.get(IDLE_URL, exc=TimeoutError())
    result = await hass.config_entries.options.async_init(entry.entry_id)
    offered = {o["value"] for o in result["data_schema"].schema[CONF_PRINTERS].config["options"]}
    assert offered == {"p-a", "p-b"}


@pytest.mark.parametrize("value", [14, 3601])
async def test_options_interval_bounds(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, value
) -> None:
    entry = _entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    aioclient_mock.get(IDLE_URL, json=IDLE)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with pytest.raises(InvalidData, match="scan_interval"):
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_PRINTERS: ["p-a"], CONF_AUTO_ADD: True, CONF_SCAN_INTERVAL: value},
        )


# ── Strings ──────────────────────────────────────────────────────────────────


def test_every_error_and_abort_has_a_string() -> None:
    strings = json.loads((INTEGRATION / "strings.json").read_text())
    assert set(strings["config"]["error"]) >= {"invalid_auth", "cannot_connect", "unknown"}
    assert set(strings["config"]["abort"]) >= {
        "already_configured",
        "reauth_successful",
        "wrong_account",
    }
    for step in ("user", "select_printers", "reauth_confirm"):
        data = strings["config"]["step"][step]["data"]
        assert set(strings["config"]["step"][step]["data_description"]) == set(data)
    init = strings["options"]["step"]["init"]
    assert (
        set(init["data"])
        == set(init["data_description"])
        == {
            CONF_PRINTERS,
            CONF_AUTO_ADD,
            CONF_SCAN_INTERVAL,
        }
    )


def test_english_translation_matches_strings() -> None:
    assert json.loads((INTEGRATION / "translations" / "en.json").read_text()) == json.loads(
        (INTEGRATION / "strings.json").read_text()
    )


# ── Reauth, from the QA review ───────────────────────────────────────────────


async def test_reauth_refuses_a_key_belonging_to_another_entry(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    other = MockConfigEntry(domain=DOMAIN, unique_id="otherkey", data={CONF_API_KEY: OTHER_KEY})
    other.add_to_hass(hass)
    _mock_account(aioclient_mock)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_API_KEY] == fx.API_KEY
    assert entry.unique_id == fx.KEY_ID


async def test_reauth_with_the_same_key_id_is_not_a_collision(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    _mock_account(aioclient_mock)
    rotated = f"{fx.KEY_ID}.arotatedsecretvalue000"
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: rotated}
    )
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_API_KEY] == rotated


async def test_reauth_does_not_accept_a_same_named_idle_printer_with_another_id(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    # "Bay 1" is idle under p-a in the new account; the entry knows Bay 1 as p-x.
    entry = _entry(hass, known={"p-x": "Bay 1"})
    _mock_account(aioclient_mock)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["reason"] == "wrong_account"


async def test_reauth_accepts_an_active_row_by_its_printer_id(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass, known={"p-q": "Renamed since"})
    _mock_account(
        aioclient_mock,
        idle=[],
        active=[{"printer_id": "p-q", "printer_name": "New name", "status": "printing"}],
    )
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["reason"] == "reauth_successful"


async def test_reauth_cannot_verify_while_no_printer_is_listed_then_completes(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    _mock_account(aioclient_mock, idle=[], active=[])
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_verify_account"}
    assert entry.data[CONF_API_KEY] == fx.API_KEY
    aioclient_mock.clear_requests()
    _mock_account(aioclient_mock)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["reason"] == "reauth_successful"


async def test_reauth_never_puts_the_key_in_the_title(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Story 408621: the title no longer names the key, so a new key leaves it be."""
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, title="FlowQ")
    _mock_account(aioclient_mock)
    result = await entry.start_reauth_flow(hass)
    await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: OTHER_KEY})
    assert entry.title == "FlowQ"

    hass.config_entries.async_update_entry(entry, title="My farm")
    third = "thirdkey.yetanothersecret12345"
    result = await entry.start_reauth_flow(hass)
    await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_API_KEY: third})
    assert entry.unique_id == "thirdkey"
    assert entry.title == "My farm"


@pytest.mark.parametrize("step", ["user", "reauth"])
async def test_an_unexpected_exception_carrying_the_key_is_not_logged(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, caplog, step
) -> None:
    caplog.set_level(logging.DEBUG)
    if step == "user":
        result = await _start(hass)
    else:
        result = await _entry(hass).start_reauth_flow(hass)
    with patch(
        "custom_components.flowq.config_flow.FlowQClient.idle_printers",
        side_effect=RuntimeError(f"leaked {fx.API_KEY}"),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_API_KEY: fx.API_KEY}
        )
    assert result["errors"] == {"base": "unknown"}
    assert "RuntimeError" in caplog.text
    assert fx.API_KEY.split(".", 1)[1] not in caplog.text


async def test_reauth_with_the_same_key_id_needs_no_printers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    entry = _entry(hass)
    _mock_account(aioclient_mock, idle=[], active=[])
    rotated = f"{fx.KEY_ID}.arotatedsecretvalue000"
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: rotated}
    )
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_API_KEY] == rotated


async def test_a_second_key_for_an_account_already_set_up_aborts(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _entry(hass, known={"p-c": "Bay 3"})
    _mock_account(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_a_second_key_for_another_account_is_set_up(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _entry(hass, known={"p-x": "Elsewhere"})
    _mock_account(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["step_id"] == "select_printers"


async def test_printers_a_running_entry_remembers_count_as_its_account(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    from types import SimpleNamespace

    entry = _entry(hass, known={})
    entry.runtime_data = SimpleNamespace(known={"p-a": "Bay 1"})
    _mock_account(aioclient_mock)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_KEY: OTHER_KEY}
    )
    assert result["reason"] == "already_configured"
