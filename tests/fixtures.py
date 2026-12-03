"""FlowQ responses, as recorded from the live service, with synthetic names and ids.

Two recordings exist and they disagree with each other and with FlowQ's
document. Both are kept as they were seen: a fixture tidied to match the
document would test a service that does not exist. Names and ids are synthetic
placeholders; the shapes are what was measured.
"""

from __future__ import annotations

from typing import Any

# A key with the documented "<key id>.<secret>" form that does not have a real
# key's shape (a real key id is a UUID).
API_KEY = "keyid123.secretvalue456789"
KEY_ID = "keyid123"

# ── 2026-08-17 recording ────────────────────────────────────────────────────
# Wrapped in objects. The idle listing holds finished and stopped printers; the
# active listing holds an idle row, a negative time_left, a null file while
# printing, and an undocumented printer_id, and one added paused row (the status
# was recorded; that row's other fields were not).
CAPTURE_0817_IDLE: dict[str, Any] = {
    "printers": [
        {"id": "printer-a", "name": "Printer A", "status": "idle"},
        {"id": "printer-b", "name": "Printer B", "status": "finished"},
        {"id": "printer-c", "name": "Printer C", "status": "stopped"},
    ]
}
CAPTURE_0817_ACTIVE: dict[str, Any] = {
    "prints": [
        {
            "printer_id": "printer-a",
            "printer_name": "Printer A",
            "status": "printing",
            "time_left": 2520,
            "file": "bracket_v3.3mf",
        },
        {
            "printer_id": "printer-d",
            "printer_name": "Printer D",
            "status": "printing",
            "time_left": -18209,
            "file": "clip_a.3mf",
        },
        {"printer_id": "printer-e", "printer_name": "Printer E", "status": "idle"},
        # The recording notes list paused rows in this listing; the sidecar's
        # fixture kept none, so one is added here with the recorded status.
        {"printer_id": "printer-g", "printer_name": "Printer G", "status": "paused"},
        {
            "printer_id": "printer-f",
            "printer_name": "Printer F",
            "status": "printing",
            "time_left": 600,
            "file": None,
        },
    ]
}
# ── 2026-09-16 recording ────────────────────────────────────────────────────
# 12 idle rows {id, name, status}; 18 active rows {id, printer_name, status,
# file, time_left}, no printer_id; 30 distinct ids, disjoint; 19 names, 11 of
# them in both listings under different ids.
BOTH = [f"Printer {i:02d}" for i in range(11)]
IDLE_ONLY = ["Printer 11"]
ACTIVE_ONLY = [f"Printer {i:02d}" for i in range(12, 19)]

CAPTURE_0916_IDLE: dict[str, Any] = {
    "printers": [
        {"id": f"idle-{i:02d}", "name": name, "status": "idle"}
        for i, name in enumerate(BOTH + IDLE_ONLY)
    ]
}
CAPTURE_0916_ACTIVE: dict[str, Any] = {
    "prints": [
        {
            "id": f"job-{i:02d}",
            "printer_name": name,
            "status": "printing",
            "file": f"part_{i:02d}.3mf",
            "time_left": 60 * (i + 1),
        }
        for i, name in enumerate(BOTH + ACTIVE_ONLY)
    ]
}

# ── The documented shape: bare arrays ───────────────────────────────────────
DOCUMENTED_IDLE: list[dict[str, Any]] = CAPTURE_0916_IDLE["printers"]
DOCUMENTED_ACTIVE: list[dict[str, Any]] = CAPTURE_0916_ACTIVE["prints"]
