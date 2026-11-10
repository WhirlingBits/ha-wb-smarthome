"""Events of WB Smarthome devices: event entities, device triggers and tag scans."""

from __future__ import annotations

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("event", "trigger", "tag"), WbEvent)


class WbEvent(WbSmarthomeEntity, EventEntity):
    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        if wb.type == "event":
            self._attr_event_types = list(wb.options or ())
            self._attr_device_class = enum_or_none(EventDeviceClass, wb.device_class)
        elif wb.type == "trigger":
            # A trigger fires one kind of event, named after its type (e.g. "button_short_press")
            self._attr_event_types = [wb.trigger_type or "trigger"]
            if wb.name is None and wb.trigger_subtype:
                self._attr_name = wb.trigger_subtype
        else:
            self._attr_event_types = ["scan"]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.wb_device.subscribe_event(self._on_event))

    @callback
    def _on_event(self, entity_id: str, event: str, value: str | None) -> None:
        if entity_id != self.wb.id:
            return
        if self.wb.type == "trigger":
            event = self._attr_event_types[0]
        if event not in self._attr_event_types:
            return
        self._trigger_event(event, {"value": value} if value is not None else None)
        self.async_write_ha_state()
