"""Date entities of WB Smarthome devices (ISO 8601: YYYY-MM-DD)."""

from __future__ import annotations

from datetime import date

from homeassistant.components.date import DateEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("date",), WbDate)


class WbDate(WbSmarthomeEntity, DateEntity):
    @callback
    def _update_from_device(self) -> None:
        try:
            self._attr_native_value = date.fromisoformat(self.wb_value() or "")
        except ValueError:
            self._attr_native_value = None

    async def async_set_value(self, value: date) -> None:
        await self.send(value.isoformat())
