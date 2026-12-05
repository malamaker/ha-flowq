"""The FlowQ public API client: every call this integration makes to FlowQ.

One module, so the contract lives in one place. It uses Home Assistant's own
aiohttp session and adds no third-party dependency.

## The contract

FlowQ publishes an OpenAPI document ("FlowQ Public API", v1.0.0 when this was
written). The parts used here:

- ``GET /public/v1/printer/idle``: printers that are online and in an
  idle-equivalent state, ``{id, name, status}``. Its ``id`` is the printer id.
- ``GET /public/v1/printer/active``: one row per running print,
  ``{id, printer_name, status, file, time_left}``. Its ``id`` is documented as
  the identifier of the *print job*, not of the printer, so it is never used as
  a printer id here. Rows are tied to printers by name, elsewhere.
- ``POST /public/v1/printer/ready`` with ``{"printer_ids": [...]}``, answering
  ``{successful_ids, failed_ids}`` with no reason for a failure.
- Bearer authentication with a key of the form ``<key id>.<secret>``, and a
  limit of 300 authenticated requests per minute per account.

## Shapes seen in the wild, kept on purpose

Responses recorded from the live service differ from the document in ways this
module tolerates rather than rejects: listings wrapped in an object
(``{"printers": [...]}`` / ``{"prints": [...]}``) as well as bare arrays,
``finished`` and ``stopped`` printers in the idle listing, ``idle`` and
``paused`` rows in the active listing, a negative ``time_left`` for a print that
ended hours earlier, ``file`` of null while printing (the print was not started
through FlowQ), and an undocumented ``printer_id`` on some active rows.

## The key

The API key travels only in the ``Authorization`` header. No exception raised
here carries a message built from a library error, and none keeps one as its
cause or context: the error is raised after the library's exception has been
dropped, because aiohttp's error objects can carry the request, headers and
all.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any, Final

import aiohttp

BASE_URL: Final = "https://api.infinityflow3d.com"
IDLE_PATH: Final = "/public/v1/printer/idle"
ACTIVE_PATH: Final = "/public/v1/printer/active"
READY_PATH: Final = "/public/v1/printer/ready"
REQUEST_TIMEOUT_S: Final = 15


class FlowQError(Exception):
    """FlowQ answered in a way this integration cannot use, for no known reason."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class FlowQAuthError(FlowQError):
    """FlowQ refused the key (401 or 403), or the key is empty or contains
    invalid characters (raised by ``FlowQClient()``; ``status`` is None).
    Asking again will not help."""


class FlowQConnectionError(FlowQError):
    """FlowQ could not be reached, failed (5xx), or sent an unusable body.

    Asking again later could get a different answer.
    """


class FlowQNoAnswerError(FlowQConnectionError):
    """No answer came: a timeout or a transport error. A request that changes
    something may or may not have reached FlowQ."""


class FlowQRateLimitError(FlowQConnectionError):
    """FlowQ answered 429. ``retry_after`` is its Retry-After in seconds, if given."""

    def __init__(self, message: str, *, retry_after: float | None) -> None:
        super().__init__(message, status=429)
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class IdlePrinter:
    """A row of the idle listing. ``id`` is a FlowQ printer id."""

    id: str
    name: str
    status: str | None


@dataclass(frozen=True, slots=True)
class ActivePrint:
    """A row of the active listing: a running print, not a printer.

    ``job_id`` is the print job's id when FlowQ sends one (the document does not
    require it). ``printer_name`` is the only documented link to a printer.
    ``printer_id`` is an undocumented field seen on some recorded rows; it is
    kept as data and never treated as a job id. ``time_left`` is seconds
    remaining, or None when FlowQ sent nothing usable (null, a non-number, a
    non-finite number, or a negative value).
    """

    job_id: str | None
    printer_id: str | None
    printer_name: str | None
    status: str | None
    file: str | None
    time_left: int | None


@dataclass(frozen=True, slots=True)
class ReadyResult:
    """FlowQ's answer to a ready request. Failures carry no reason."""

    successful: tuple[str, ...]
    failed: tuple[str, ...]


def key_id(api_key: str) -> str:
    """The public half of a ``<key id>.<secret>`` key: safe to store as an id.

    A key without a dot has no public half, so nothing of it is returned.
    """
    if "." not in api_key:
        return ""
    return api_key.split(".", 1)[0].strip()


def _retry_after(raw: str | None) -> float | None:
    """Retry-After in seconds. The HTTP-date form is ignored, not guessed at."""
    if raw is None:
        return None
    try:
        value = float(raw.strip())
    except ValueError:
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _text(raw: Any) -> str | None:
    if raw is None or isinstance(raw, (dict, list)):
        return None
    value = str(raw).strip()
    return value or None


def _seconds_left(raw: Any) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if isinstance(raw, float) and not math.isfinite(raw):
        return None
    value = int(raw)
    return value if value >= 0 else None


_LOGGER = logging.getLogger(__name__)

#: Listings already reported for carrying extra keys, so the log says it once.
_WARNED_EXTRA: set[str] = set()


def _rows(body: Any, wrapper: str) -> list[dict[str, Any]]:
    """The list of row objects from a bare array or a ``{wrapper: [...]}`` object.

    An object without the wrapper key is not an empty fleet: it is an answer
    this module does not understand, and reading it as "no printers" would
    turn a fault into a plausible result.
    """
    if isinstance(body, dict):
        if wrapper not in body:
            raise FlowQConnectionError("FlowQ listing object had no rows")
        extra = sorted(set(body) - {wrapper})
        if extra and wrapper not in _WARNED_EXTRA:
            # Keys beside the rows could be paging (next, total, has_more):
            # FlowQ has never sent any, and nothing here asks for a second
            # page, so say so once rather than miss printers quietly. Names
            # only; a value could be a cursor or anything else.
            _WARNED_EXTRA.add(wrapper)
            _LOGGER.warning(
                "FlowQ's %s listing carried keys this integration does not read: %s."
                " If FlowQ now pages its listings, printers beyond the first page"
                " are not shown; please report it",
                wrapper,
                ", ".join(repr(k[:40]) for k in extra),
            )
        body = body[wrapper]
    if not isinstance(body, list):
        raise FlowQConnectionError("FlowQ listing was not a list")
    return [row for row in body if isinstance(row, dict)]


class FlowQClient:
    """Calls to FlowQ's public API with one account's key.

    Raises FlowQAuthError for an empty key or one with control characters or
    spaces, so construct it inside the same ``try`` as the first call.
    """

    def __init__(
        self, session: aiohttp.ClientSession, api_key: str, *, base_url: str = BASE_URL
    ) -> None:
        api_key = api_key.strip()
        if not api_key or any(ord(c) < 0x21 or ord(c) == 0x7F for c in api_key):
            raise FlowQAuthError("The API key is empty or contains invalid characters")
        self._session = session
        self._key = api_key
        self._base = base_url.rstrip("/")

    def __repr__(self) -> str:
        return f"FlowQClient(key_id={key_id(self._key)!r})"

    async def _request(self, method: str, path: str, *, json: Any = None) -> Any:
        label = f"{method} {path}"
        try:
            async with self._session.request(
                method,
                f"{self._base}{path}",
                headers={
                    "Authorization": f"Bearer {self._key}",
                    "Accept": "application/json",
                },
                json=json,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S),
            ) as response:
                status = response.status
                if status in (401, 403):
                    raise FlowQAuthError(f"{label}: FlowQ refused the API key", status=status)
                if status == 429:
                    raise FlowQRateLimitError(
                        f"{label}: FlowQ rate limit reached",
                        retry_after=_retry_after(response.headers.get("Retry-After")),
                    )
                if status >= 500:
                    raise FlowQConnectionError(f"{label}: FlowQ returned {status}", status=status)
                if status >= 400:
                    raise FlowQError(f"{label}: FlowQ returned {status}", status=status)
                try:
                    return await response.json(content_type=None)
                except ValueError:
                    pass
                raise FlowQConnectionError(
                    f"{label}: FlowQ returned a body that is not JSON", status=status
                )
        except FlowQError:
            raise
        except TimeoutError:
            failure = "timed out"
        except aiohttp.ClientError as exc:
            failure = type(exc).__name__
        # Raised here, outside the except blocks, so the library's exception is
        # neither the cause nor the context of what callers see.
        raise FlowQNoAnswerError(f"{label}: {failure}")

    async def idle_printers(self) -> list[IdlePrinter]:
        """The idle listing. Rows without an id are dropped."""
        rows = _rows(await self._request("GET", IDLE_PATH), "printers")
        return [
            IdlePrinter(
                id=str(row["id"]).strip(),
                name=_text(row.get("name")) or "",
                status=_text(row.get("status")),
            )
            for row in rows
            if _text(row.get("id"))
        ]

    async def active_prints(self) -> list[ActivePrint]:
        """The active listing. Rows with neither an id nor a printer name are dropped."""
        rows = _rows(await self._request("GET", ACTIVE_PATH), "prints")
        return [
            ActivePrint(
                job_id=_text(row.get("id")),
                printer_id=_text(row.get("printer_id")),
                printer_name=_text(row.get("printer_name")),
                status=_text(row.get("status")),
                file=_text(row.get("file")),
                time_left=_seconds_left(row.get("time_left")),
            )
            for row in rows
            if _text(row.get("id")) or _text(row.get("printer_name"))
        ]

    async def mark_ready(self, printer_ids: list[str]) -> ReadyResult:
        """Mark printers ready. An id FlowQ lists in neither result counts as failed."""
        body = await self._request("POST", READY_PATH, json={"printer_ids": printer_ids})
        if not isinstance(body, dict):
            raise FlowQConnectionError("FlowQ ready response was not an object")
        # Absent or null is an empty list; anything else that is not a list is unreadable.
        raw = [body.get("successful_ids"), body.get("failed_ids")]
        lists = [[] if ids is None else ids for ids in raw]
        if not all(isinstance(ids, list) for ids in lists):
            raise FlowQConnectionError("FlowQ ready response lists were malformed")
        successful = tuple(str(i) for i in lists[0])
        failed = [str(i) for i in lists[1]]
        failed += [i for i in printer_ids if i not in successful and i not in failed]
        return ReadyResult(successful=successful, failed=tuple(failed))
