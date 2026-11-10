"""Diagnostics of the WB Smarthome integration."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_TOKEN
from homeassistant.core import HomeAssistant

from . import WbSmarthomeConfigEntry

TO_REDACT = {CONF_TOKEN, "mac"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: WbSmarthomeConfigEntry) -> dict[str, Any]:
    device = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "connected": device.connected,
        "info": async_redact_data(asdict(device.info), TO_REDACT) if device.info else None,
        "entities": [asdict(e) for e in device.entities.values()],
        "states": [{"id": i, "channel": c, "value": v} for (i, c), v in device.states.items()],
    }
