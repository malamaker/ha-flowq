"""Per-printer sensors: status, time left and current file."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import STATUS_OPTIONS
from .coordinator import FlowQConfigEntry, FlowQCoordinator, PrinterState
from .entity import FlowQPrinterEntity, add_printer_entities

# The coordinator does all I/O; entities only read its data.
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class FlowQSensorDescription(SensorEntityDescription):
    """A printer sensor and how to read its value."""

    value: Callable[[PrinterState], Any]


SENSORS: tuple[FlowQSensorDescription, ...] = (
    FlowQSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=STATUS_OPTIONS,
        value=lambda p: p.status if p.status in STATUS_OPTIONS else None,
    ),
    FlowQSensorDescription(
        key="time_left",
        translation_key="time_left",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        # Shown as "209 min" rather than "12,537.00 s". Home Assistant applies a
        # suggested unit only when the entity is first registered; existing
        # entities are moved by the version 1.2 migration in __init__.py.
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        value=lambda p: p.time_left,
    ),
    FlowQSensorDescription(
        key="current_file",
        translation_key="current_file",
        value=lambda p: p.file,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FlowQConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add sensors for every exposed printer, now and as new ones are listed."""
    add_printer_entities(
        entry,
        async_add_entities,
        lambda coordinator, printer_id: (
            FlowQSensor(coordinator, printer_id, description) for description in SENSORS
        ),
    )


class FlowQSensor(FlowQPrinterEntity, SensorEntity):
    """One value of one printer."""

    entity_description: FlowQSensorDescription

    def __init__(
        self,
        coordinator: FlowQCoordinator,
        printer_id: str,
        description: FlowQSensorDescription,
    ) -> None:
        super().__init__(coordinator, printer_id, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        printer = self.printer
        return None if printer is None else self.entity_description.value(printer)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The status sensor keeps FlowQ's own value, known or not."""
        if self.entity_description.key != "status" or self.printer is None:
            return None
        return {"raw_status": self.printer.status}
