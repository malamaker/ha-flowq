"""HACS layout, manifest, version and repository files.

These checks run in `make check` because the HACS action and hassfest can only
run on GitHub; a broken manifest should fail on the developer's machine first.
"""

import ast
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

import pytest
from awesomeversion import AwesomeVersion

from .conftest import INTEGRATION, ROOT

MANIFEST_KEYS = {
    "domain": "flowq",
    "integration_type": "hub",
    "iot_class": "cloud_polling",
    "requirements": [],
}
# Unmodified Apache-2.0 text, as GitHub's licence detection needs it.
APACHE_2_SHA256 = "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"


def _manifest() -> dict:
    return json.loads((INTEGRATION / "manifest.json").read_text())


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} is not a PNG"
    return struct.unpack(">II", data[16:24])


def test_exactly_one_integration() -> None:
    found = [p.name for p in (ROOT / "custom_components").iterdir() if p.is_dir()]
    assert found == ["flowq"]


def test_manifest_has_every_required_key() -> None:
    manifest = _manifest()
    for key, value in MANIFEST_KEYS.items():
        assert manifest[key] == value, key
    for key in ("name", "version", "documentation", "issue_tracker", "codeowners"):
        assert manifest.get(key), f"manifest.json is missing {key}"
    assert manifest["documentation"].startswith("https://")
    assert manifest["issue_tracker"].startswith("https://")
    assert AwesomeVersion(manifest["version"]).valid


def test_manifest_declares_no_config_flow_yet() -> None:
    # hassfest fails a manifest that declares a flow with no config_flow.py, so
    # the key arrives in the same commit as the file.
    manifest = _manifest()
    assert manifest.get("config_flow", False) == (INTEGRATION / "config_flow.py").exists()


def test_hacs_json() -> None:
    hacs = json.loads((ROOT / "hacs.json").read_text())
    assert hacs["name"]
    assert AwesomeVersion(hacs["homeassistant"]) >= AwesomeVersion("2026.3.0")


@pytest.mark.parametrize(("name", "size"), [("icon.png", 256), ("icon@2x.png", 512)])
def test_brand_icon(name: str, size: int) -> None:
    assert _png_size(INTEGRATION / "brand" / name) == (size, size)


def test_changelog_top_entry_matches_manifest_version() -> None:
    changelog = (ROOT / "CHANGELOG.md").read_text()
    match = re.search(r"^## \[?v?([0-9][^\]\s]*)\]?", changelog, re.MULTILINE)
    assert match, "CHANGELOG.md has no version heading"
    manifest_version = _manifest()["version"]
    assert match.group(1) == manifest_version, (
        f"CHANGELOG top entry {match.group(1)} != manifest version {manifest_version}"
    )


def test_integration_imports_only_what_home_assistant_ships() -> None:
    # voluptuous ships with Home Assistant and is how config flows declare forms.
    allowed = set(sys.stdlib_module_names) | {"aiohttp", "homeassistant", "voluptuous"}
    for path in INTEGRATION.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            else:
                continue
            for name in names:
                assert name.split(".")[0] in allowed, f"{path.name} imports {name}"


@pytest.mark.parametrize(
    "relative",
    [
        "README.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "LICENSE",
        "NOTICE",
        ".github/ISSUE_TEMPLATE/bug_report.yml",
        ".github/ISSUE_TEMPLATE/feature_request.yml",
        ".github/workflows/ci.yml",
        ".github/dependabot.yml",
    ],
)
def test_repository_file_exists(relative: str) -> None:
    assert (ROOT / relative).is_file(), relative


def test_licence_is_unmodified_apache_2() -> None:
    assert hashlib.sha256((ROOT / "LICENSE").read_bytes()).hexdigest() == APACHE_2_SHA256


def test_readme_has_a_hacs_install_section() -> None:
    readme = (ROOT / "README.md").read_text()
    assert "Custom repositories" in readme
    assert "https://github.com/malamaker/ha-flowq" in readme
