"""Valves of WB Smarthome devices."""

from __future__ import annotations

from homeassistant.components.valve import ValveDeviceClass, ValveEntity, ValveEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("valve",), WbValve)


class WbValve(WbSmarthomeEntity, ValveEntity):
    """Either OPEN/CLOSE/STOP with states open/closed/opening/closing, or a position 0..100
    (``attrs.reports_position``, command kind "number")."""

    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        self._attr_device_class = enum_or_none(ValveDeviceClass, wb.device_class)
        command = wb.command
        self._attr_reports_position = command is not None and command.kind == "number"
        if self._attr_reports_position:
            features = ValveEntityFeature.OPEN | ValveEntityFeature.CLOSE | ValveEntityFeature.SET_POSITION
        else:
            features = ValveEntityFeature(0)
            values = command.values if command and command.values else ()
            if "OPEN" in values:
                features |= ValveEntityFeature.OPEN
            if "CLOSE" in values:
                features |= ValveEntityFeature.CLOSE
            if "STOP" in values:
                features |= ValveEntityFeature.STOP
        self._attr_supported_features = features

    @callback
    def _update_from_device(self) -> None:
        raw = (self.wb_value() or "").lower()
        self._attr_is_opening = raw == "opening"
        self._attr_is_closing = raw == "closing"
        if self._attr_reports_position:
            position = self.wb_float()
            self._attr_current_valve_position = int(position) if position is not None else None
            self._attr_is_closed = None if position is None else position == 0
        else:
            self._attr_is_closed = None if raw not in ("open", "closed") else raw == "closed"

    async def async_open_valve(self) -> None:
        await self.send(100 if self._attr_reports_position else "OPEN")

    async def async_close_valve(self) -> None:
        await self.send(0 if self._attr_reports_position else "CLOSE")

    async def async_stop_valve(self) -> None:
        await self.send("STOP")

    async def async_set_valve_position(self, position: int) -> None:
        await self.send(position)
