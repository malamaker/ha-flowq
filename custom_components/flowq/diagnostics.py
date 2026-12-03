"""Diagnostics download. It is what a user attaches to a public issue, so it
carries shapes and states and nothing that names the account, a printer or a
job: no key, no FlowQ id, no printer name, no file name.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .const import CONF_AUTO_ADD, CONF_KNOWN, CONF_PRINTERS, CONF_SCAN_INTERVAL, STATUS_OPTIONS
from .coordinator import FlowQConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FlowQConfigEntry
) -> dict[str, Any]:
    """Counts, statuses and timings; every identifying value is left out, not masked."""
    coordinator = entry.runtime_data
    data = coordinator.data
    options = entry.options
    printers = sorted(data.printers.values(), key=lambda p: (p.status or "", p.time_left or 0))
    return {
        "options": {
            "known_printers": len(options.get(CONF_KNOWN, {})),
            "selected_printers": len(options.get(CONF_PRINTERS, [])),
            "auto_add": options.get(CONF_AUTO_ADD),
            "scan_interval": options.get(CONF_SCAN_INTERVAL),
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "update_interval_s": coordinator.update_interval.total_seconds(),
            "remembered_printers": len(coordinator.known),
            "exposed_printers": sum(1 for p in coordinator.known if coordinator.exposed(p)),
        },
        "latest_update": {
            "idle_listing_answered": data.idle_ok,
            "active_listing_answered": data.active_ok,
            "printers_present": len(data.printers),
            "printers": [
                {
                    # A status this version does not know is free text from FlowQ.
                    "status": (
                        p.status
                        if p.status in STATUS_OPTIONS
                        else ("unlisted" if p.status else None)
                    ),
                    "time_left": p.time_left,
                    "has_file": p.file is not None,
                }
                for p in printers
            ],
        },
    }
