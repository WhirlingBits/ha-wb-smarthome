"""Switches of WB Smarthome devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("switch",), WbSwitch)


class WbSwitch(WbSmarthomeEntity, SwitchEntity):
    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        self._attr_device_class = enum_or_none(SwitchDeviceClass, wb.device_class)

    @callback
    def _update_from_device(self) -> None:
        value = self.wb_value()
        self._attr_is_on = None if value is None else value == "ON"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.send("ON")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.send("OFF")
