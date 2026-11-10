"""Binary sensors of WB Smarthome devices."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("binary_sensor",), WbBinarySensor)


class WbBinarySensor(WbSmarthomeEntity, BinarySensorEntity):
    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        self._attr_device_class = enum_or_none(BinarySensorDeviceClass, wb.device_class)

    @callback
    def _update_from_device(self) -> None:
        value = self.wb_value()
        self._attr_is_on = None if value is None else value == "ON"
        self._attr_extra_state_attributes = self.wb_json("attributes") or None
