"""Firmware updates of WB Smarthome devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.update import UpdateDeviceClass, UpdateEntity, UpdateEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import WbSmarthomeConfigEntry
from .entity import WbSmarthomeEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("update",), WbUpdate)


class WbUpdate(WbSmarthomeEntity, UpdateEntity):
    """State JSON like the Home Assistant MQTT update: installed_version, latest_version, ..."""

    def __init__(self, device, wb) -> None:
        super().__init__(device, wb)
        self._attr_device_class = enum_or_none(UpdateDeviceClass, wb.device_class)
        if wb.command is not None:
            self._attr_supported_features = UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS

    @callback
    def _update_from_device(self) -> None:
        state = self.wb_json()
        self._attr_installed_version = state.get("installed_version")
        self._attr_latest_version = state.get("latest_version", self._attr_installed_version)
        self._attr_title = state.get("title")
        self._attr_release_summary = state.get("release_summary")
        self._attr_release_url = state.get("release_url")
        self._attr_in_progress = bool(state.get("in_progress", False))
        progress = state.get("update_percentage")
        self._attr_update_percentage = progress if isinstance(progress, (int, float)) else None

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        await self.send("INSTALL")
