"""Numbers of WB Smarthome devices."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, attr, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("number",), WbNumber)


class WbNumber(WbSmarthomeEntity, NumberEntity):
    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        self._attr_device_class = enum_or_none(NumberDeviceClass, wb.device_class)
        self._attr_native_unit_of_measurement = wb.unit
        if wb.min is not None and wb.max is not None:
            self._attr_native_min_value = wb.min
            self._attr_native_max_value = wb.max
        if wb.step:
            self._attr_native_step = wb.step
        self._attr_mode = enum_or_none(NumberMode, attr(wb, "mode")) or NumberMode.AUTO

    @callback
    def _update_from_device(self) -> None:
        self._attr_native_value = self.wb_float()

    async def async_set_native_value(self, value: float) -> None:
        await self.send(value)
