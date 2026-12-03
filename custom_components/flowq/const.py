"""Constants for the FlowQ integration."""

from typing import Final

DOMAIN: Final = "flowq"

# Options. CONF_KNOWN maps every printer id this entry has seen to its name;
# CONF_PRINTERS lists the ids the user has ticked. A known printer that is not
# ticked was deselected on purpose. A printer that is not known yet is new, and
# becomes a device only when CONF_AUTO_ADD is on.
CONF_KNOWN: Final = "known_printers"
CONF_PRINTERS: Final = "printers"
CONF_AUTO_ADD: Final = "auto_add"
CONF_SCAN_INTERVAL: Final = "scan_interval"

DEFAULT_AUTO_ADD: Final = True
DEFAULT_SCAN_INTERVAL: Final = 30
MIN_SCAN_INTERVAL: Final = 15
MAX_SCAN_INTERVAL: Final = 3600

# Every status FlowQ's document lists (v1.0.0). The recorded captures used no
# other value. Anything else reads unknown and is kept as raw_status.
STATUS_OPTIONS: Final = [
    "preparing",
    "starting",
    "printing",
    "idle",
    "busy",
    "ready",
    "attention",
    "paused",
    "stopped",
    "finished",
    "error",
]
# When several active rows name one printer, a row in one of these is the
# current one; the others are leftovers such as an idle row.
RUNNING_STATUSES: Final = frozenset(
    {"preparing", "starting", "printing", "busy", "attention", "paused"}
)

STORE_VERSION: Final = 1
# hass.data key for the printers with a Ready press waiting, per entry. It is
# kept outside the coordinator so a reload mid-press cannot let a second through.
PRESSING_KEY: Final = f"{DOMAIN}_pressing"
