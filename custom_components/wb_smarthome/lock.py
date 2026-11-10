"""Locks of WB Smarthome devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.lock import LockEntity, LockEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("lock",), WbLock)


class WbLock(WbSmarthomeEntity, LockEntity):
    """States like the Home Assistant MQTT lock: LOCKED, UNLOCKED, LOCKING, UNLOCKING, JAMMED, OPEN, OPENING."""

    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        values = wb.command.values if wb.command and wb.command.values else ()
        if "OPEN" in values:
            self._attr_supported_features = LockEntityFeature.OPEN

    @callback
    def _update_from_device(self) -> None:
        state = (self.wb_value() or "").upper()
        self._attr_is_locked = None if not state else state == "LOCKED"
        self._attr_is_locking = state == "LOCKING"
        self._attr_is_unlocking = state == "UNLOCKING"
        self._attr_is_jammed = state == "JAMMED"
        self._attr_is_open = state == "OPEN"
        self._attr_is_opening = state == "OPENING"

    async def async_lock(self, **kwargs: Any) -> None:
        await self.send("LOCK")

    async def async_unlock(self, **kwargs: Any) -> None:
        await self.send("UNLOCK")

    async def async_open(self, **kwargs: Any) -> None:
        await self.send("OPEN")
