"""Base entities: one device per printer, and one service device per account."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import FlowQConfigEntry, FlowQCoordinator, PrinterState


@callback
def add_printer_entities(
    entry: FlowQConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    make: Callable[[FlowQCoordinator, str], Iterable[Entity]],
) -> None:
    """Add a platform's entities for every exposed printer, now and as new ones are listed."""
    coordinator = entry.runtime_data
    added: set[str] = set()

    @callback
    def add_new() -> None:
        # A printer deleted by the user is no longer known; if it returns it is new.
        added.intersection_update(coordinator.known)
        new = [p for p in coordinator.known if p not in added and coordinator.exposed(p)]
        if new:
            added.update(new)
            async_add_entities(e for printer_id in new for e in make(coordinator, printer_id))

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class FlowQEntity(CoordinatorEntity[FlowQCoordinator]):
    """Names come from translation keys, prefixed with the device's name."""

    _attr_has_entity_name = True


class FlowQPrinterEntity(FlowQEntity):
    """An entity of one printer, available while a listing shows that printer."""

    def __init__(self, coordinator: FlowQCoordinator, printer_id: str, key: str) -> None:
        super().__init__(coordinator)
        self.printer_id = printer_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{printer_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, printer_id)},
            name=coordinator.known.get(printer_id, printer_id),
            via_device_id=coordinator.account_device_id,
        )

    @property
    def printer(self) -> PrinterState | None:
        """The printer as of the latest update, or None when no listing showed it."""
        return self.coordinator.data.printers.get(self.printer_id)

    @property
    def available(self) -> bool:
        return super().available and self.printer is not None


class FlowQAccountEntity(FlowQEntity):
    """An entity of the FlowQ account itself."""

    def __init__(self, coordinator: FlowQCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="FlowQ",
            entry_type=DeviceEntryType.SERVICE,
        )
