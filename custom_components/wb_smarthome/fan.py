"""Fans of WB Smarthome devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.fan import DIRECTION_FORWARD, DIRECTION_REVERSE, FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("fan",), WbFan)


class WbFan(WbSmarthomeEntity, FanEntity):
    """Main state ON/OFF, channels percentage, preset_mode, oscillation, direction."""

    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        features = FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF
        if wb.channel_command("percentage"):
            features |= FanEntityFeature.SET_SPEED
        preset = wb.channel_command("preset_mode")
        if preset and preset.values:
            features |= FanEntityFeature.PRESET_MODE
            self._attr_preset_modes = list(preset.values)
        if wb.channel_command("oscillation"):
            features |= FanEntityFeature.OSCILLATE
        if wb.channel_command("direction"):
            features |= FanEntityFeature.DIRECTION
        self._attr_supported_features = features

    @callback
    def _update_from_device(self) -> None:
        value = self.wb_value()
        self._attr_is_on = None if value is None else value == "ON"
        percentage = self.wb_float("percentage")
        self._attr_percentage = int(percentage) if percentage is not None else None
        self._attr_preset_mode = self.wb_value("preset_mode")
        oscillation = self.wb_value("oscillation")
        self._attr_oscillating = None if oscillation is None else oscillation == "oscillate_on"
        direction = self.wb_value("direction")
        self._attr_current_direction = direction if direction in (DIRECTION_FORWARD, DIRECTION_REVERSE) else None

    @property
    def is_on(self) -> bool | None:
        return self._attr_is_on

    async def async_turn_on(
        self, percentage: int | None = None, preset_mode: str | None = None, **kwargs: Any
    ) -> None:
        await self.send("ON")
        if percentage is not None:
            await self.send(percentage, channel="percentage")
        if preset_mode is not None:
            await self.send(preset_mode, channel="preset_mode")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.send("OFF")

    async def async_set_percentage(self, percentage: int) -> None:
        await self.send(percentage, channel="percentage")

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self.send(preset_mode, channel="preset_mode")

    async def async_oscillate(self, oscillating: bool) -> None:
        await self.send("oscillate_on" if oscillating else "oscillate_off", channel="oscillation")

    async def async_set_direction(self, direction: str) -> None:
        await self.send(direction, channel="direction")
