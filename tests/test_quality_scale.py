"""docs/quality-scale.md accounts for every Bronze and Silver rule."""

import re

import pytest

from .conftest import ROOT

# Home Assistant 2026.10.4, script/hassfest/quality_scale.py.
BRONZE = [
    "action-setup",
    "appropriate-polling",
    "brands",
    "common-modules",
    "config-flow",
    "config-flow-test-coverage",
    "dependency-transparency",
    "docs-actions",
    "docs-conditions",
    "docs-high-level-description",
    "docs-installation-instructions",
    "docs-removal-instructions",
    "docs-triggers",
    "entity-event-setup",
    "entity-unique-id",
    "has-entity-name",
    "runtime-data",
    "test-before-configure",
    "test-before-setup",
    "unique-config-entry",
]
SILVER = [
    "action-exceptions",
    "config-entry-unloading",
    "docs-configuration-parameters",
    "docs-installation-parameters",
    "entity-unavailable",
    "integration-owner",
    "log-when-unavailable",
    "parallel-updates",
    "reauthentication-flow",
    "test-coverage",
]
ROW = re.compile(r"^\|\s*([a-z0-9-]+)\s*\|\s*(done|planned|exempt)\s*\|\s*(.*?)\s*\|\s*$")


def _rows() -> dict[str, tuple[str, str]]:
    rows = {}
    for line in (ROOT / "docs" / "quality-scale.md").read_text().splitlines():
        if match := ROW.match(line):
            rows[match.group(1)] = (match.group(2), match.group(3))
    return rows


@pytest.mark.parametrize("rule", BRONZE + SILVER)
def test_rule_is_accounted_for(rule: str) -> None:
    rows = _rows()
    assert rule in rows, f"{rule} is missing from docs/quality-scale.md"
    status, note = rows[rule]
    if status == "planned":
        assert re.search(r"\b\d+\.\d+\.\d+\b", note), f"{rule} is planned but names no release"
    if status == "exempt":
        assert len(note) > 10, f"{rule} is exempt without a reason"
