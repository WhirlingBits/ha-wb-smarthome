"""The integration must use its embedded copy of wb-smarthome, not a package from PyPI."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant

from .conftest import setup_entry

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "custom_components" / "wb_smarthome"
LIB_REPO = ROOT.parent / "wb-smarthome"


def test_no_requirements() -> None:
    manifest = json.loads((INTEGRATION / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["requirements"] == []


def test_no_import_of_the_installed_package() -> None:
    pattern = re.compile(r"^\s*(from|import)\s+wb_smarthome\b", re.MULTILINE)
    offenders = [
        p.relative_to(ROOT)
        for p in INTEGRATION.rglob("*.py")
        if "lib" not in p.relative_to(INTEGRATION).parts and pattern.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == [], f"use 'from .lib.wb_smarthome import ...' in {offenders}"


def test_embedded_lib_has_no_simulator() -> None:
    assert not (INTEGRATION / "lib" / "wb_smarthome" / "simulator.py").exists()


async def test_runtime_uses_embedded_client(hass: HomeAssistant, simulator) -> None:
    entry = await setup_entry(hass, simulator)
    assert type(entry.runtime_data).__module__ == "custom_components.wb_smarthome.lib.wb_smarthome.device"


@pytest.mark.skipif(not LIB_REPO.exists(), reason="wb-smarthome not checked out next to this repository")
def test_embedded_lib_is_up_to_date() -> None:
    result = subprocess.run(
        [str(ROOT / "tools" / "sync_lib.sh"), "--check", str(LIB_REPO)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr + "\nrun tools/sync_lib.sh"
