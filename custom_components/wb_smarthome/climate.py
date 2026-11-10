"""Thermostats of WB Smarthome devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, attr, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("climate",), WbClimate)


class WbClimate(WbSmarthomeEntity, ClimateEntity):
    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        self._attr_temperature_unit = (
            UnitOfTemperature.FAHRENHEIT if attr(wb, "temperature_unit") == "F" else UnitOfTemperature.CELSIUS
        )
        if attr(wb, "min_temp") is not None:
            self._attr_min_temp = float(attr(wb, "min_temp"))
        if attr(wb, "max_temp") is not None:
            self._attr_max_temp = float(attr(wb, "max_temp"))
        if attr(wb, "temp_step") is not None:
            self._attr_target_temperature_step = float(attr(wb, "temp_step"))

        mode_cmd = wb.channel_command("mode")
        modes = [m for m in (enum_or_none(HVACMode, v) for v in (mode_cmd.values or ())) if m] if mode_cmd else []
        self._attr_hvac_modes = modes or [HVACMode.AUTO]

        features = ClimateEntityFeature(0)
        if wb.channel_command("temperature"):
            features |= ClimateEntityFeature.TARGET_TEMPERATURE
        if wb.channel_command("temperature_low") and wb.channel_command("temperature_high"):
            features |= ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
        if wb.channel_command("target_humidity"):
            features |= ClimateEntityFeature.TARGET_HUMIDITY
        fan = wb.channel_command("fan_mode")
        if fan and fan.values:
            features |= ClimateEntityFeature.FAN_MODE
            self._attr_fan_modes = list(fan.values)
        preset = wb.channel_command("preset_mode")
        if preset and preset.values:
            features |= ClimateEntityFeature.PRESET_MODE
            self._attr_preset_modes = list(preset.values)
        swing = wb.channel_command("swing_mode")
        if swing and swing.values:
            features |= ClimateEntityFeature.SWING_MODE
            self._attr_swing_modes = list(swing.values)
        if HVACMode.OFF in self._attr_hvac_modes and len(self._attr_hvac_modes) > 1:
            features |= ClimateEntityFeature.TURN_OFF | ClimateEntityFeature.TURN_ON
        self._attr_supported_features = features

    @callback
    def _update_from_device(self) -> None:
        mode = enum_or_none(HVACMode, self.wb_value("mode"))
        if mode is None and not self.wb.has_channel("mode"):
            mode = HVACMode.AUTO
        self._attr_hvac_mode = mode
        self._attr_hvac_action = enum_or_none(HVACAction, self.wb_value("action"))
        self._attr_current_temperature = self.wb_float("current_temperature")
        self._attr_current_humidity = self.wb_float("current_humidity")
        self._attr_target_temperature = self.wb_float("temperature")
        self._attr_target_temperature_low = self.wb_float("temperature_low")
        self._attr_target_temperature_high = self.wb_float("temperature_high")
        self._attr_target_humidity = self.wb_float("target_humidity")
        self._attr_fan_mode = self.wb_value("fan_mode")
        self._attr_preset_mode = self.wb_value("preset_mode")
        self._attr_swing_mode = self.wb_value("swing_mode")

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self.send(hvac_mode.value, channel="mode")

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if ATTR_TEMPERATURE in kwargs:
            await self.send(kwargs[ATTR_TEMPERATURE], channel="temperature")
        if ATTR_TARGET_TEMP_LOW in kwargs:
            await self.send(kwargs[ATTR_TARGET_TEMP_LOW], channel="temperature_low")
        if ATTR_TARGET_TEMP_HIGH in kwargs:
            await self.send(kwargs[ATTR_TARGET_TEMP_HIGH], channel="temperature_high")
        if "hvac_mode" in kwargs and kwargs["hvac_mode"] is not None:
            await self.async_set_hvac_mode(kwargs["hvac_mode"])

    async def async_set_humidity(self, humidity: int) -> None:
        await self.send(humidity, channel="target_humidity")

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        await self.send(fan_mode, channel="fan_mode")

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self.send(preset_mode, channel="preset_mode")

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        await self.send(swing_mode, channel="swing_mode")
