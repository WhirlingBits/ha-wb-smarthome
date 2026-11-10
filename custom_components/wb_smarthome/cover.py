"""Covers of WB Smarthome devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.cover import (
    ATTR_POSITION,
    ATTR_TILT_POSITION,
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("cover",), WbCover)


class WbCover(WbSmarthomeEntity, CoverEntity):
    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        self._attr_device_class = enum_or_none(CoverDeviceClass, wb.device_class)
        features = CoverEntityFeature(0)
        values = wb.command.values if wb.command and wb.command.values else ()
        if "OPEN" in values:
            features |= CoverEntityFeature.OPEN
        if "CLOSE" in values:
            features |= CoverEntityFeature.CLOSE
        if "STOP" in values:
            features |= CoverEntityFeature.STOP
        if wb.channel_command("position"):
            features |= CoverEntityFeature.SET_POSITION
        if wb.channel_command("tilt"):
            features |= CoverEntityFeature.SET_TILT_POSITION
        self._attr_supported_features = features

    @callback
    def _update_from_device(self) -> None:
        state = (self.wb_value() or "").lower()
        position = self.wb_float("position") if self.wb.has_channel("position") else None
        self._attr_current_cover_position = int(position) if position is not None else None
        tilt = self.wb_float("tilt") if self.wb.has_channel("tilt") else None
        self._attr_current_cover_tilt_position = int(tilt) if tilt is not None else None
        self._attr_is_opening = state == "opening"
        self._attr_is_closing = state == "closing"
        if state in ("open", "closed"):
            self._attr_is_closed = state == "closed"
        elif position is not None:
            self._attr_is_closed = position == 0
        else:
            self._attr_is_closed = None

    async def async_open_cover(self, **kwargs: Any) -> None:
        await self.send("OPEN")

    async def async_close_cover(self, **kwargs: Any) -> None:
        await self.send("CLOSE")

    async def async_stop_cover(self, **kwargs: Any) -> None:
        await self.send("STOP")

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        await self.send(kwargs[ATTR_POSITION], channel="position")

    async def async_set_cover_tilt_position(self, **kwargs: Any) -> None:
        await self.send(kwargs[ATTR_TILT_POSITION], channel="tilt")
