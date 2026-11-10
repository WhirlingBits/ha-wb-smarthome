"""Sensors of WB Smarthome devices."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, attr, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("sensor",), WbSensor)


class WbSensor(WbSmarthomeEntity, SensorEntity):
    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        self._attr_device_class = enum_or_none(SensorDeviceClass, wb.device_class)
        self._attr_state_class = enum_or_none(SensorStateClass, wb.state_class)
        self._attr_native_unit_of_measurement = wb.unit
        precision = attr(wb, "suggested_display_precision")
        if isinstance(precision, (int, float)):
            self._attr_suggested_display_precision = int(precision)
        # Numeric if HA expects a number (unit, state class or numeric device class)
        self._numeric = bool(wb.unit or wb.state_class) or (
            self._attr_device_class is not None
            and self._attr_device_class
            not in (SensorDeviceClass.ENUM, SensorDeviceClass.DATE, SensorDeviceClass.TIMESTAMP)
        )

    @callback
    def _update_from_device(self) -> None:
        if self._numeric:
            self._attr_native_value = self.wb_float()
        else:
            self._attr_native_value = self.wb_value()
        self._attr_extra_state_attributes = self.wb_json("attributes") or None
