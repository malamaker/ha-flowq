"""The FlowQ integration.

Connects Home Assistant to a FlowQ print farm through FlowQ's public API. A
config entry is one FlowQ account; each printer it exposes is a device.
"""

from __future__ import annotations

from typing import Any

from homeassistant.const import CONF_API_KEY, CONF_UNIT_OF_MEASUREMENT, Platform, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .api import FlowQAuthError, FlowQClient
from .config_flow import account_title
from .const import DOMAIN, PRESSING_KEY, STORE_VERSION
from .coordinator import FlowQConfigEntry, FlowQCoordinator

# Configured through the UI only; YAML configuration is not supported.
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the integration. Nothing to do until a config entry exists."""
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: FlowQConfigEntry) -> bool:
    """Bring an entry written by an older version up to this one.

    1.1 to 1.2: Time left is shown in minutes. A suggested unit reaches only
    entities registered after it was added, so existing ones are moved here,
    once, the way Home Assistant moves units itself. A unit the user chose is
    left alone. An entry at 1.2 still loads in 0.1.0: Home Assistant accepts a
    higher minor version. A higher major version never reaches this function;
    Home Assistant refuses it first.

    1.2 to 1.3: the account is titled "FlowQ" rather than "FlowQ (<key id>)".
    Only the exact old title is replaced; any other is the user's own name.
    """
    if entry.minor_version < 2:
        _show_time_left_in_minutes(hass, entry)
        hass.config_entries.async_update_entry(entry, minor_version=2)
    if entry.minor_version < 3:
        updates: dict[str, Any] = {"minor_version": 3}
        if entry.title == f"FlowQ ({entry.unique_id})":
            others = hass.config_entries.async_entries(DOMAIN)
            updates["title"] = account_title({e.title for e in others if e is not entry})
        hass.config_entries.async_update_entry(entry, **updates)
    return True


def _show_time_left_in_minutes(hass: HomeAssistant, entry: FlowQConfigEntry) -> None:
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.domain != Platform.SENSOR or not entity.unique_id.endswith("_time_left"):
            continue
        if CONF_UNIT_OF_MEASUREMENT in entity.options.get(Platform.SENSOR, {}):
            continue  # the user picked a unit
        private = dict(entity.options.get(f"{Platform.SENSOR}.private") or {})
        private["suggested_unit_of_measurement"] = UnitOfTime.MINUTES
        registry.async_update_entity_options(
            entity.entity_id, f"{Platform.SENSOR}.private", private
        )


async def async_setup_entry(hass: HomeAssistant, entry: FlowQConfigEntry) -> bool:
    """Set up one FlowQ account."""
    try:
        client = FlowQClient(async_get_clientsession(hass), entry.data[CONF_API_KEY])
    except FlowQAuthError:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="auth_failed"
        ) from None
    coordinator = FlowQCoordinator(hass, entry, client)
    await coordinator.async_load()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    # The account device exists before any printer names it as its hub.
    coordinator.account_device_id = (
        dr.async_get(hass)
        .async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="FlowQ",
            entry_type=dr.DeviceEntryType.SERVICE,
        )
        .id
    )
    _remove_unexposed_devices(hass, entry, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: FlowQConfigEntry) -> bool:
    """Unload one FlowQ account."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_save()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: FlowQConfigEntry) -> None:
    """Delete what the entry stored, so adding the account again starts clean."""
    await Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()
    hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    hass.data.get(PRESSING_KEY, {}).pop(entry.entry_id, None)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: FlowQConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Let the user delete a printer that was in neither listing of the latest update.

    Only after an update in which both listings answered: a printer missing
    because a listing failed is not missing. It may still be offline rather
    than gone; the user decides, and FlowQ listing it again brings it back.
    """
    coordinator: FlowQCoordinator | None = getattr(entry, "runtime_data", None)
    if coordinator is None or not coordinator.last_update_success:
        return False
    data = coordinator.data
    ids = {i[1] for i in device.identifiers if i[0] == DOMAIN}
    if not (data.idle_ok and data.active_ok) or entry.entry_id in ids or ids & set(data.printers):
        return False
    await coordinator.async_forget(ids)
    return True


@callback
def _remove_unexposed_devices(
    hass: HomeAssistant, entry: FlowQConfigEntry, coordinator: FlowQCoordinator
) -> None:
    """A printer unticked in options loses its device, and so its entities."""
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        ids = {i[1] for i in device.identifiers if i[0] == DOMAIN}
        if entry.entry_id in ids or any(coordinator.exposed(i) for i in ids):
            continue
        registry.async_remove_device(device.id)
