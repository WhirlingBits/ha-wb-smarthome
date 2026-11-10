"""Date/time entities of WB Smarthome devices (ISO 8601 with optional zone)."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.datetime import DateTimeEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("datetime",), WbDateTime)


class WbDateTime(WbSmarthomeEntity, DateTimeEntity):
    @callback
    def _update_from_device(self) -> None:
        try:
            value = datetime.fromisoformat(self.wb_value() or "")
        except ValueError:
            self._attr_native_value = None
            return
        if value.tzinfo is None:
            # Without a zone the device means the local time of Home Assistant
            value = value.replace(tzinfo=dt_util.get_default_time_zone())
        self._attr_native_value = value

    async def async_set_value(self, value: datetime) -> None:
        await self.send(dt_util.as_local(value).replace(microsecond=0).isoformat())
