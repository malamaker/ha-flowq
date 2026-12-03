"""Fail unless config_flow.py is fully covered and every other module is above 95%.

Every module in the integration must be in the report: one left out (by a
narrowed --cov, say) fails rather than passing unchecked.

Reads the JSON report pytest-cov writes (lines and branches together). The same
command runs in make check and in CI, so the two cannot disagree.
"""

import json
import sys
from pathlib import Path

FLOOR = 95.0
FULL = {"config_flow.py"}
PACKAGE = Path(__file__).resolve().parent.parent / "custom_components" / "flowq"

report = json.loads(Path(sys.argv[1]).read_text())
failures = []
reported = {path.rsplit("/", 1)[-1] for path in report["files"]}
for module in sorted(p.name for p in PACKAGE.glob("*.py")):
    if module not in reported:
        failures.append(f"{module}: not in the coverage report")
for path, data in sorted(report["files"].items()):
    name = path.rsplit("/", 1)[-1]
    covered = data["summary"]["percent_covered"]
    need = 100.0 if name in FULL else FLOOR
    if covered < need or (need < 100 and covered <= FLOOR):
        failures.append(
            f"{path}: {covered:.2f}% is not above {FLOOR:g}%"
            if need < 100
            else f"{path}: {covered:.2f}% < 100%"
        )
if not report["files"]:
    failures.append("the report lists no files")
for line in failures:
    print(f"coverage gate: {line}")
print(f"coverage gate: {len(report['files'])} modules checked, {len(failures)} below target")
sys.exit(1 if failures else 0)
