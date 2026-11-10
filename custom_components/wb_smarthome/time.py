"""Time entities of WB Smarthome devices (ISO 8601: hh:mm:ss)."""

from __future__ import annotations

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("time",), WbTime)


class WbTime(WbSmarthomeEntity, TimeEntity):
    @callback
    def _update_from_device(self) -> None:
        try:
            self._attr_native_value = time.fromisoformat(self.wb_value() or "")
        except ValueError:
            self._attr_native_value = None

    async def async_set_value(self, value: time) -> None:
        # The device expects exactly hh:mm:ss
        await self.send(value.replace(microsecond=0).strftime("%H:%M:%S"))
