"""Lights of WB Smarthome devices (JSON schema of the Home Assistant MQTT light)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ATTR_TRANSITION,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, attr, setup_platform

SUPPORTED = {ColorMode.ONOFF, ColorMode.BRIGHTNESS, ColorMode.RGB, ColorMode.COLOR_TEMP}


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("light",), WbLight)


class WbLight(WbSmarthomeEntity, LightEntity):
    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        modes = set()
        for mode in attr(wb, "supported_color_modes", []) or []:
            try:
                if ColorMode(mode) in SUPPORTED:
                    modes.add(ColorMode(mode))
            except ValueError:
                continue
        if not modes:
            modes = {ColorMode.BRIGHTNESS} if attr(wb, "brightness") else {ColorMode.ONOFF}
        self._attr_supported_color_modes = modes
        self._scale = float(attr(wb, "brightness_scale", 255) or 255)
        self._kelvin = bool(attr(wb, "color_temp_kelvin", False))
        self._attr_min_color_temp_kelvin = int(attr(wb, "min_kelvin", 2000))
        self._attr_max_color_temp_kelvin = int(attr(wb, "max_kelvin", 6535))
        effects = attr(wb, "effect_list")
        if attr(wb, "effect") and isinstance(effects, list):
            self._attr_effect_list = effects
            self._attr_supported_features |= LightEntityFeature.EFFECT
        if attr(wb, "transition", False):
            self._attr_supported_features |= LightEntityFeature.TRANSITION

    @callback
    def _update_from_device(self) -> None:
        state = self.wb_json()
        self._attr_is_on = None if "state" not in state else state["state"] == "ON"
        if isinstance(state.get("brightness"), (int, float)):
            self._attr_brightness = round(state["brightness"] / self._scale * 255)
        color = state.get("color")
        if isinstance(color, dict) and all(k in color for k in ("r", "g", "b")):
            self._attr_rgb_color = (int(color["r"]), int(color["g"]), int(color["b"]))
        if isinstance(state.get("color_temp"), (int, float)) and state["color_temp"] > 0:
            ct = state["color_temp"]
            self._attr_color_temp_kelvin = int(ct) if self._kelvin else round(1_000_000 / ct)
        if isinstance(state.get("effect"), str):
            self._attr_effect = state["effect"]
        mode = state.get("color_mode")
        try:
            self._attr_color_mode = ColorMode(mode) if mode else None
        except ValueError:
            self._attr_color_mode = None
        if self._attr_color_mode not in self._attr_supported_color_modes:
            self._attr_color_mode = next(iter(self._attr_supported_color_modes))

    async def async_turn_on(self, **kwargs: Any) -> None:
        cmd: dict[str, Any] = {"state": "ON"}
        if ATTR_BRIGHTNESS in kwargs:
            cmd["brightness"] = round(kwargs[ATTR_BRIGHTNESS] / 255 * self._scale)
        if ATTR_RGB_COLOR in kwargs:
            r, g, b = kwargs[ATTR_RGB_COLOR]
            cmd["color"] = {"r": r, "g": g, "b": b}
        if ATTR_COLOR_TEMP_KELVIN in kwargs:
            k = kwargs[ATTR_COLOR_TEMP_KELVIN]
            cmd["color_temp"] = k if self._kelvin else round(1_000_000 / k)
        if ATTR_EFFECT in kwargs:
            cmd["effect"] = kwargs[ATTR_EFFECT]
        if ATTR_TRANSITION in kwargs:
            cmd["transition"] = kwargs[ATTR_TRANSITION]
        await self.send(cmd)

    async def async_turn_off(self, **kwargs: Any) -> None:
        cmd: dict[str, Any] = {"state": "OFF"}
        if ATTR_TRANSITION in kwargs:
            cmd["transition"] = kwargs[ATTR_TRANSITION]
        await self.send(cmd)
