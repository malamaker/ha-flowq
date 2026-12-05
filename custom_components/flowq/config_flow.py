"""Config and options flows for FlowQ.

Setup asks for a FlowQ API key, proves it with an authenticated listing call,
then lets the user choose which printers become devices. Reauthentication
replaces the key in place. The options flow changes the printer selection,
whether newly seen printers are added automatically, and the poll interval.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_API_KEY
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    ActivePrint,
    FlowQAuthError,
    FlowQClient,
    FlowQConnectionError,
    FlowQError,
    IdlePrinter,
    key_id,
)
from .const import (
    CONF_AUTO_ADD,
    CONF_KNOWN,
    CONF_PRINTERS,
    CONF_SCAN_INTERVAL,
    DEFAULT_AUTO_ADD,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

KEY_SCHEMA = vol.Schema(
    {vol.Required(CONF_API_KEY): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))}
)


class _InvalidKeyError(Exception):
    """The key has no key id, so it cannot identify an account."""


async def _read_account(
    hass: HomeAssistant, api_key: str
) -> tuple[str, list[IdlePrinter], list[ActivePrint]]:
    """Prove the key with the idle listing; read the active listing if it answers.

    Returns the key id, the idle printers and the active prints (empty when the
    active listing failed: it is context, and its failure says nothing about
    the key).
    """
    kid = key_id(api_key.strip())
    if not kid:
        raise _InvalidKeyError
    client = FlowQClient(async_get_clientsession(hass), api_key)
    idle = await client.idle_printers()
    try:
        active = await client.active_prints()
    except FlowQError:
        active = []
    return kid, idle, active


def _error_for(err: Exception) -> str:
    """The form error for a failed key check."""
    if isinstance(err, (FlowQAuthError, _InvalidKeyError)):
        return "invalid_auth"
    if isinstance(err, FlowQConnectionError):
        return "cannot_connect"
    return "unknown"


def account_title(taken: set[str]) -> str:
    """ "FlowQ", or "FlowQ 2" and up when another account already has the name.

    Until 0.1.1 the title was "FlowQ (<key id>)", which put the public half of
    the API key on the account device for anyone looking at the dashboard.
    """
    title, n = "FlowQ", 1
    while title in taken:
        n += 1
        title = f"FlowQ {n}"
    return title


def _printer_options(known: Mapping[str, str]) -> list[SelectOptionDict]:
    """Selector options, labelled by name; a repeated name gets its id's start."""
    names = list(known.values())
    return [
        SelectOptionDict(value=pid, label=name if names.count(name) == 1 else f"{name} ({pid[:8]})")
        for pid, name in sorted(known.items(), key=lambda item: (item[1].lower(), item[0]))
    ]


class FlowQConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a FlowQ account."""

    VERSION = 1
    MINOR_VERSION = 3

    def __init__(self) -> None:
        self._api_key = ""
        self._key_id = ""
        self._known: dict[str, str] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> FlowQOptionsFlow:
        """The options flow for an entry."""
        return FlowQOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the API key and prove it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            try:
                kid, idle, _ = await _read_account(self.hass, api_key)
            except (FlowQError, _InvalidKeyError) as err:
                errors["base"] = _error_for(err)
            except Exception as err:  # any failure must reach the form as "unknown"
                # The type only: an unexpected exception's text could carry the key.
                _LOGGER.error("Unexpected %s while checking the FlowQ API key", type(err).__name__)
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(kid)
                self._abort_if_unique_id_configured()
                if self._another_entry_knows({p.id for p in idle}):
                    # Another key for an account already set up: its printers
                    # would be the same devices and entities twice.
                    return self.async_abort(reason="already_configured")
                self._api_key, self._key_id = api_key, kid
                self._known = {p.id: p.name or p.id for p in idle}
                if not self._known:
                    return self._create([])
                return await self.async_step_select_printers()
        return self.async_show_form(step_id="user", data_schema=KEY_SCHEMA, errors=errors)

    def _another_entry_knows(self, printer_ids: set[str]) -> bool:
        for entry in self._async_current_entries(include_ignore=False):
            known = set(entry.options.get(CONF_KNOWN, {}))
            coordinator = getattr(entry, "runtime_data", None)
            if coordinator is not None:
                known |= set(coordinator.known)
            if known & printer_ids:
                return True
        return False

    async def async_step_select_printers(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose which of the printers found become devices."""
        if user_input is not None:
            selected = [p for p in user_input.get(CONF_PRINTERS, []) if p in self._known]
            return self._create(selected, auto_add=user_input[CONF_AUTO_ADD])
        schema = vol.Schema(
            {
                vol.Optional(CONF_PRINTERS, default=list(self._known)): SelectSelector(
                    SelectSelectorConfig(
                        options=_printer_options(self._known),
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Required(CONF_AUTO_ADD, default=DEFAULT_AUTO_ADD): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="select_printers",
            data_schema=schema,
            description_placeholders={"count": str(len(self._known))},
        )

    @callback
    def _create(
        self, selected: list[str], *, auto_add: bool = DEFAULT_AUTO_ADD
    ) -> ConfigFlowResult:
        return self.async_create_entry(
            title=account_title({e.title for e in self._async_current_entries()}),
            data={CONF_API_KEY: self._api_key},
            options={
                CONF_KNOWN: dict(self._known),
                CONF_PRINTERS: selected,
                CONF_AUTO_ADD: auto_add,
                CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
            },
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """FlowQ refused the stored key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a replacement key for the same account."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            api_key = user_input[CONF_API_KEY].strip()
            try:
                kid, idle, active = await _read_account(self.hass, api_key)
            except (FlowQError, _InvalidKeyError) as err:
                errors["base"] = _error_for(err)
            except Exception as err:  # any failure must reach the form as "unknown"
                # The type only: an unexpected exception's text could carry the key.
                _LOGGER.error("Unexpected %s while checking the FlowQ API key", type(err).__name__)
                errors["base"] = "unknown"
            else:
                known: Mapping[str, str] = entry.options.get(CONF_KNOWN, {})
                other = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, kid)
                if other is not None and other.entry_id != entry.entry_id:
                    return self.async_abort(reason="already_configured")
                # The same key id is the same account: FlowQ accepted the key.
                check_account = bool(known) and kid != entry.unique_id
                if check_account and not idle and not active:
                    # The key works but sees no printer at all, so the account
                    # cannot be confirmed either way. Try again later.
                    errors["base"] = "cannot_verify_account"
                elif check_account and not _same_account(known, idle, active):
                    return self.async_abort(reason="wrong_account")
                else:
                    # The title no longer names the key, so a new key leaves it be.
                    return self.async_update_reload_and_abort(
                        entry, unique_id=kid, data_updates={CONF_API_KEY: api_key}
                    )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=KEY_SCHEMA,
            errors=errors,
            description_placeholders={"title": entry.title},
        )


def _same_account(
    known: Mapping[str, str], idle: list[IdlePrinter], active: list[ActivePrint]
) -> bool:
    """Whether the new key sees at least one printer this entry already knows.

    FlowQ has no endpoint naming the account, so the printers are the evidence.
    Idle rows carry printer ids, so only an id match counts for them: the same
    name under a different id is a different printer. Busy printers are absent
    from the idle listing, so an active row counts by its (undocumented)
    printer id, or else by name, which is the only link the document gives.
    """
    ids = {p.id for p in idle} | {a.printer_id for a in active if a.printer_id}
    if ids & set(known):
        return True
    return bool({a.printer_name for a in active if a.printer_name} & set(known.values()))


class FlowQOptionsFlow(OptionsFlowWithReload):
    """Change which printers are devices, auto-add, and the poll interval."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """One form with every option."""
        options = self.config_entry.options
        known: dict[str, str] = dict(options.get(CONF_KNOWN, {}))
        if user_input is None:
            # Offer printers that appeared since setup too: those the running
            # entry has seen, and those FlowQ lists idle now. Best effort: the
            # stored list is still offered when FlowQ cannot be reached.
            coordinator = getattr(self.config_entry, "runtime_data", None)
            if coordinator is not None:
                for printer_id, name in coordinator.known.items():
                    known.setdefault(printer_id, name)
            try:
                client = FlowQClient(
                    async_get_clientsession(self.hass), self.config_entry.data[CONF_API_KEY]
                )
                for printer in await client.idle_printers():
                    known[printer.id] = printer.name or printer.id
            except FlowQError:
                pass
            self._known = known
        else:
            known = self._known
            selected = [p for p in user_input.get(CONF_PRINTERS, []) if p in known]
            return self.async_create_entry(
                data={
                    CONF_KNOWN: known,
                    CONF_PRINTERS: selected,
                    CONF_AUTO_ADD: user_input[CONF_AUTO_ADD],
                    CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
                }
            )
        selected = [p for p in options.get(CONF_PRINTERS, []) if p in known]
        auto_add = options.get(CONF_AUTO_ADD, DEFAULT_AUTO_ADD)
        if auto_add:
            # New printers are on by default when auto-add is on.
            selected += [p for p in known if p not in options.get(CONF_KNOWN, {})]
        schema = vol.Schema(
            {
                vol.Optional(CONF_PRINTERS, default=selected): SelectSelector(
                    SelectSelectorConfig(
                        options=_printer_options(known),
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Required(CONF_AUTO_ADD, default=auto_add): BooleanSelector(),
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
