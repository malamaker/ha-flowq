"""Reads FlowQ on a timer and turns its two listings into one view per printer.

FlowQ has no list of an account's printers. It has two listings whose ids are
different namespaces (measured 2026-09-16: 12 idle rows and 18 active rows, 30
distinct ids, 11 names in both under different ids). So:

- the ids of ``/printer/idle`` are the printer ids; an id from
  ``/printer/active`` is never used as one;
- an active row belongs to a known printer when exactly one known printer has
  its name;
- every printer ever listed idle is remembered (a ``Store``), because a printer
  that is busy when Home Assistant starts is absent from the idle listing.
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    ActivePrint,
    FlowQAuthError,
    FlowQClient,
    FlowQError,
    FlowQRateLimitError,
    IdlePrinter,
)
from .const import (
    CONF_AUTO_ADD,
    CONF_KNOWN,
    CONF_PRINTERS,
    CONF_SCAN_INTERVAL,
    DEFAULT_AUTO_ADD,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    PRESSING_KEY,
    RUNNING_STATUSES,
    STATUS_OPTIONS,
    STORE_VERSION,
)

_LOGGER = logging.getLogger(__name__)

type FlowQConfigEntry = ConfigEntry[FlowQCoordinator]


@dataclass(frozen=True, slots=True)
class PrinterState:
    """One printer as of the latest update. ``status`` is FlowQ's raw value."""

    id: str
    name: str
    status: str | None
    time_left: int | None
    file: str | None


@dataclass(frozen=True, slots=True)
class FlowQData:
    """The latest update: the printers present in a listing that answered."""

    printers: dict[str, PrinterState]
    idle_ok: bool
    active_ok: bool


def _current_row(rows: list[ActivePrint]) -> ActivePrint:
    """The row that describes what the printer is doing now."""
    return next((r for r in rows if r.status in RUNNING_STATUSES), rows[0])


class FlowQCoordinator(DataUpdateCoordinator[FlowQData]):
    """One FlowQ account."""

    config_entry: FlowQConfigEntry

    def __init__(self, hass: HomeAssistant, entry: FlowQConfigEntry, client: FlowQClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="FlowQ",
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.client = client
        # Every printer id ever listed idle, with its latest FlowQ name.
        self.known: dict[str, str] = {}
        self._store: Store[dict[str, dict[str, str]]] = Store(
            hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        # The Retry-After deadline lives outside the coordinator, so it still
        # holds when a failed setup is retried with a new one.
        self._deadlines: dict[str, datetime] = hass.data.setdefault(DOMAIN, {})
        self.account_device_id: str | None = None
        # Printers with a Ready press waiting for FlowQ.
        self.pressing: set[str] = hass.data.setdefault(PRESSING_KEY, {}).setdefault(
            entry.entry_id, set()
        )
        self._failing: set[str] = set()
        self._logged_unmatched: set[str] = set()
        self._logged_ambiguous: set[str] = set()
        self._logged_statuses: set[str] = set()

    async def async_load(self) -> None:
        """The printers known at setup plus every one remembered since."""
        stored = await self._store.async_load() or {}
        self.known = dict(self.config_entry.options.get(CONF_KNOWN, {}))
        self.known.update(stored.get("printers", {}))

    async def async_save(self) -> None:
        """Write the remembered printers now (a pending delayed write is replaced)."""
        await self._store.async_save({"printers": dict(self.known)})

    async def async_forget(self, printer_ids: set[str]) -> None:
        """Drop printers from memory and from the options, so they return only as new."""
        for printer_id in printer_ids:
            self.known.pop(printer_id, None)
        options = self.config_entry.options
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            options={
                **options,
                CONF_KNOWN: {
                    k: v for k, v in options.get(CONF_KNOWN, {}).items() if k not in printer_ids
                },
                CONF_PRINTERS: [p for p in options.get(CONF_PRINTERS, []) if p not in printer_ids],
            },
        )
        await self.async_save()
        # Platforms track which printers have entities; tell them these are gone,
        # so a printer that comes back is added again.
        self.async_update_listeners()

    def exposed(self, printer_id: str) -> bool:
        """Whether this printer is a device: ticked, or new while auto-add is on."""
        options = self.config_entry.options
        if printer_id in options.get(CONF_PRINTERS, []):
            return True
        new = printer_id not in options.get(CONF_KNOWN, {})
        return new and options.get(CONF_AUTO_ADD, DEFAULT_AUTO_ADD)

    def held_seconds(self) -> float | None:
        """Seconds left before FlowQ may be called again, or None when it may be now."""
        not_before = self._deadlines.get(self.config_entry.entry_id)
        if not_before is None:
            return None
        left = (not_before - dt_util.utcnow()).total_seconds()
        return left if left > 0 else None

    def hold_for(self, err: FlowQRateLimitError) -> float:
        """Send nothing to FlowQ until its Retry-After (or one interval) has passed."""
        wait = (
            err.retry_after if err.retry_after is not None else self.update_interval.total_seconds()
        )
        self._deadlines[self.config_entry.entry_id] = dt_util.utcnow() + timedelta(seconds=wait)
        return wait

    def _throttled(self, err: FlowQRateLimitError) -> UpdateFailed:
        wait = self.hold_for(err)
        return UpdateFailed(
            translation_domain=DOMAIN,
            translation_key="rate_limited",
            translation_placeholders={"seconds": str(math.ceil(wait))},
            retry_after=wait,
        )

    async def _read(self, listing: str) -> list[IdlePrinter] | list[ActivePrint] | None:
        """One listing, or None when it failed for a reason other than the key or a 429."""
        try:
            if listing == "idle":
                return await self.client.idle_printers()
            return await self.client.active_prints()
        except FlowQAuthError:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from None
        except FlowQRateLimitError as err:
            raise self._throttled(err) from None
        except FlowQError as err:
            _LOGGER.debug("FlowQ %s listing failed: %s", listing, err)
            return None

    async def _async_update_data(self) -> FlowQData:
        now = dt_util.utcnow()
        not_before = self._deadlines.get(self.config_entry.entry_id)
        if not_before is not None and now < not_before:
            wait = (not_before - now).total_seconds()
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="rate_limited",
                translation_placeholders={"seconds": str(math.ceil(wait))},
                retry_after=wait,
            )
        self._deadlines.pop(self.config_entry.entry_id, None)

        idle = await self._read("idle")
        active = await self._read("active")
        if idle is None and active is None:
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="update_failed")
        self._log_partial("idle", idle is not None)
        self._log_partial("active", active is not None)

        renamed = self._learn(idle or [])
        printers = self._join(idle, active)
        self._log_new_statuses(printers)
        if renamed:
            self._rename_devices(renamed)
        return FlowQData(printers=printers, idle_ok=idle is not None, active_ok=active is not None)

    def _learn(self, idle: list[IdlePrinter]) -> dict[str, str]:
        """Remember every idle printer; return the ones whose name changed."""
        renamed: dict[str, str] = {}
        changed = False
        for printer in idle:
            name = printer.name or printer.id
            old = self.known.get(printer.id)
            if old != name:
                changed = True
                if old is not None:
                    renamed[printer.id] = name
                self.known[printer.id] = name
        if changed:
            self._store.async_delay_save(lambda: {"printers": dict(self.known)}, 10)
        return renamed

    def _join(
        self, idle: list[IdlePrinter] | None, active: list[ActivePrint] | None
    ) -> dict[str, PrinterState]:
        by_name: dict[str, list[str]] = defaultdict(list)
        for pid, name in self.known.items():
            by_name[name].append(pid)
        rows: dict[str, list[ActivePrint]] = defaultdict(list)
        for row in active or []:
            if row.printer_name:
                rows[row.printer_name].append(row)

        matched: dict[str, ActivePrint] = {}
        unmatched: set[str] = set()
        ambiguous: set[str] = set()
        for name, name_rows in rows.items():
            owners = by_name.get(name, [])
            if len(owners) == 1:
                matched[owners[0]] = _current_row(name_rows)
            elif owners:
                ambiguous.add(name)
            else:
                unmatched.add(name)
        self._log_once(
            unmatched,
            self._logged_unmatched,
            logging.INFO,
            "%d active print(s) name a printer FlowQ has not listed as idle yet; "
            "it is remembered the first time it is, and added if auto-add is on",
        )
        self._log_once(
            ambiguous,
            self._logged_ambiguous,
            logging.WARNING,
            "%d printer name(s) belong to more than one printer, so their prints "
            "cannot be attached; give the printers unique names in FlowQ",
        )

        idle_by_id = {p.id: p for p in idle or []}
        printers: dict[str, PrinterState] = {}
        for pid, name in self.known.items():
            row = matched.get(pid)
            listed = idle_by_id.get(pid)
            if row is None and listed is None:
                continue
            printers[pid] = PrinterState(
                id=pid,
                name=name,
                status=row.status if row else listed.status,
                time_left=row.time_left if row else None,
                file=row.file if row else None,
            )
        return printers

    @staticmethod
    def _log_once(names: set[str], logged: set[str], level: int, message: str) -> None:
        new = names - logged
        if new:
            _LOGGER.log(level, message, len(new))
            logged.update(new)

    def _log_partial(self, listing: str, ok: bool) -> None:
        if not ok and listing not in self._failing:
            self._failing.add(listing)
            _LOGGER.warning(
                "FlowQ's %s listing is not answering; showing what the other one says", listing
            )
        elif ok and listing in self._failing:
            self._failing.discard(listing)
            _LOGGER.info("FlowQ's %s listing is answering again", listing)

    def _log_new_statuses(self, printers: dict[str, PrinterState]) -> None:
        for printer in printers.values():
            status = printer.status
            if status and status not in STATUS_OPTIONS and status not in self._logged_statuses:
                self._logged_statuses.add(status)
                _LOGGER.warning(
                    "FlowQ reported printer status %r, which this integration does not know; "
                    "it reads unknown and is kept in the raw_status attribute",
                    status,
                )

    @callback
    def _rename_devices(self, renamed: dict[str, str]) -> None:
        """A FlowQ rename renames the device; a name the user set stays in front."""
        registry = dr.async_get(self.hass)
        entry_id = self.config_entry.entry_id
        for pid, name in renamed.items():
            for device in registry.async_get_devices(
                identifiers={(DOMAIN, pid)}, config_entry_id=entry_id
            ):
                if device.name != name:
                    registry.async_update_device(device.id, name=name)
