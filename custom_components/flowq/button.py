"""The Ready button: tells FlowQ a printer's bed is clear, which can start a print.

One press is one request, never retried: a press that may have landed must not
become two. Every way a press can end raises an error the user sees, except a
confirmation, and leaves one log line naming the printer (never its id or the
key).
"""

from __future__ import annotations

import logging
import math
import time

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import FlowQAuthError, FlowQError, FlowQNoAnswerError, FlowQRateLimitError
from .const import DOMAIN
from .coordinator import FlowQConfigEntry, FlowQCoordinator
from .entity import FlowQPrinterEntity, add_printer_entities

_LOGGER = logging.getLogger(__name__)

# Concurrency is handled per printer by the button itself: a second press of
# the same printer is refused, not queued behind the first.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FlowQConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a Ready button for every exposed printer."""
    add_printer_entities(
        entry,
        async_add_entities,
        lambda coordinator, printer_id: (FlowQReadyButton(coordinator, printer_id),),
    )


class FlowQReadyButton(FlowQPrinterEntity, ButtonEntity):
    """Mark one printer ready in FlowQ."""

    def __init__(self, coordinator: FlowQCoordinator, printer_id: str) -> None:
        super().__init__(coordinator, printer_id, "ready")

    @property
    def available(self) -> bool:
        """Pressable whatever the printer's status says; FlowQ's answer decides.

        Unavailable only when the integration cannot read FlowQ at all.
        """
        return self.coordinator.last_update_success

    def _name(self) -> str:
        """The printer's FlowQ name; never its id, which FlowQ uses when it has no name."""
        name = self.coordinator.known.get(self.printer_id)
        return name if name and name != self.printer_id else "this printer"

    def _fail(
        self, key: str, started: float, outcome: str, **placeholders: str
    ) -> HomeAssistantError:
        name = self._name()
        _LOGGER.warning("Ready for %s %s (%.1f s)", name, outcome, time.monotonic() - started)
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={"printer": name, **placeholders},
        )

    async def async_press(self) -> None:
        """Send one ready request for this printer and report how it ended."""
        coordinator = self.coordinator
        started = time.monotonic()
        if self.printer_id in coordinator.pressing:
            raise self._fail("ready_in_progress", started, "not sent: a press is already waiting")
        if (held := coordinator.held_seconds()) is not None:
            raise self._fail(
                "ready_rate_limited",
                started,
                "not sent: FlowQ's rate limit is still in force",
                seconds=str(math.ceil(held)),
            )
        coordinator.pressing.add(self.printer_id)
        try:
            result = await coordinator.client.mark_ready([self.printer_id])
        except FlowQAuthError as err:
            coordinator.config_entry.async_start_reauth(self.hass)
            raise self._fail(
                "ready_auth_failed", started, "refused: FlowQ rejected the API key"
            ) from err
        except FlowQRateLimitError as err:
            # The limit is the account's: polling waits too.
            wait = coordinator.hold_for(err)
            raise self._fail(
                "ready_rate_limited",
                started,
                "refused: FlowQ's rate limit",
                seconds=str(math.ceil(wait)),
            ) from err
        except FlowQNoAnswerError as err:
            raise self._fail(
                "ready_no_answer",
                started,
                "not confirmed: no answer; it may or may not have arrived",
            ) from err
        except FlowQError as err:
            if err.status and err.status >= 400:
                raise self._fail(
                    "ready_error_status",
                    started,
                    f"failed: FlowQ answered {err.status}",
                    status=str(err.status),
                ) from err
            raise self._fail(
                "ready_unusable_answer", started, "failed: FlowQ's answer was unusable"
            ) from err
        finally:
            coordinator.pressing.discard(self.printer_id)

        if self.printer_id not in result.successful:
            raise self._fail("ready_refused", started, "refused by FlowQ, no reason given")
        _LOGGER.info(
            "Ready for %s confirmed by FlowQ (%.1f s)", self._name(), time.monotonic() - started
        )
        await coordinator.async_request_refresh()
