"""Selects of WB Smarthome devices."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("select",), WbSelect)


class WbSelect(WbSmarthomeEntity, SelectEntity):
    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        self._attr_options = list(wb.options or ())

    @callback
    def _update_from_device(self) -> None:
        value = self.wb_value()
        self._attr_current_option = value if value in self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        await self.send(option)
