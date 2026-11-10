"""Scenes of WB Smarthome devices (stored on the device, activated with "ON")."""

from __future__ import annotations

from typing import Any

from homeassistant.components.scene import Scene
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("scene",), WbScene)


class WbScene(WbSmarthomeEntity, Scene):
    async def async_activate(self, **kwargs: Any) -> None:
        await self.send("ON")
