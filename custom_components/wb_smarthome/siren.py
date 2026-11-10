"""Sirens of WB Smarthome devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.siren import SirenEntity, SirenEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("siren",), WbSiren)


class WbSiren(WbSmarthomeEntity, SirenEntity):
    _attr_supported_features = SirenEntityFeature.TURN_ON | SirenEntityFeature.TURN_OFF

    @callback
    def _update_from_device(self) -> None:
        value = self.wb_value()
        self._attr_is_on = None if value is None else value == "ON"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.send("ON")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.send("OFF")
