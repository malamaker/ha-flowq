"""The account's connectivity: whether the last read of FlowQ worked."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import FlowQConfigEntry
from .entity import FlowQAccountEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FlowQConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the account's connectivity sensor."""
    async_add_entities([FlowQReachable(entry.runtime_data, "api_reachable")])


class FlowQReachable(FlowQAccountEntity, BinarySensorEntity):
    """On after an update in which at least one FlowQ listing answered.

    Off after one that failed, including one cut short by FlowQ's rate limit
    (a 429 is an answer, but not one this integration can use). It stays
    available while FlowQ is down, which is its purpose. It says nothing about
    whether any printer can be reached.
    """

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success
