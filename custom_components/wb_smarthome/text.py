"""Text entities of WB Smarthome devices."""

from __future__ import annotations

from homeassistant.components.text import TextEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("text",), WbText)


class WbText(WbSmarthomeEntity, TextEntity):
    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        if wb.min is not None and wb.max is not None:
            self._attr_native_min = int(wb.min)
            self._attr_native_max = int(wb.max)
        else:
            self._attr_native_max = 255

    @callback
    def _update_from_device(self) -> None:
        self._attr_native_value = self.wb_value()

    async def async_set_value(self, value: str) -> None:
        await self.send(value)
