"""Base entity of the WB Smarthome integration."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from .lib.wb_smarthome import Entity as WbEntity
from .lib.wb_smarthome import WbSmarthomeDevice, WbSmarthomeError

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


def setup_platform(
    entry: Any,
    async_add_entities: AddConfigEntryEntitiesCallback,
    types: Iterable[str],
    factory: Callable[[WbSmarthomeDevice, WbEntity], Entity | None],
) -> None:
    """Create the entities of the given device types."""
    device: WbSmarthomeDevice = entry.runtime_data
    wanted = set(types)
    entities = []
    for wb in device.entities.values():
        if wb.type in wanted:
            entity = factory(device, wb)
            if entity is not None:
                entities.append(entity)
    async_add_entities(entities)


class WbSmarthomeEntity(Entity):
    """An entity of a WB Smarthome device, updated by the device's notifications."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, device: WbSmarthomeDevice, wb: WbEntity) -> None:
        self.wb_device = device
        self.wb = wb
        info = device.info
        assert info is not None
        self._attr_unique_id = f"{info.id}_{wb.id}"
        self._attr_name = wb.name  # None: the entity is the device itself
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, info.id)})
        if wb.entity_category in ("diagnostic", "config"):
            self._attr_entity_category = EntityCategory(wb.entity_category)
        self._attr_entity_registry_enabled_default = not wb.disabled_by_default
        if wb.icon:
            self._attr_icon = wb.icon

    @property
    def available(self) -> bool:
        # Sleeping devices stay available until they miss a wake-up
        return self.wb_device.available

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.wb_device.subscribe_state(self._on_state))
        self.async_on_remove(self.wb_device.subscribe_availability(self._on_connection))
        self._update_from_device()

    @callback
    def _on_state(self, entity_id: str, channel: str | None, value: str) -> None:
        if entity_id == self.wb.id:
            self._update_from_device()
            self.async_write_ha_state()

    @callback
    def _on_connection(self, connected: bool) -> None:
        self._update_from_device()
        self.async_write_ha_state()

    @callback
    def _update_from_device(self) -> None:
        """Read the cached values of the device into _attr_* (override)."""

    def wb_value(self, channel: str | None = None) -> str | None:
        return self.wb_device.state(self.wb.id, channel)

    def wb_json(self, channel: str | None = None) -> dict[str, Any]:
        raw = self.wb_value(channel)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            _LOGGER.debug("%s: state is not JSON: %s", self.wb.id, raw)
            return {}
        return data if isinstance(data, dict) else {}

    def wb_float(self, channel: str | None = None) -> float | None:
        raw = self.wb_value(channel)
        try:
            return float(raw) if raw not in (None, "") else None
        except ValueError:
            return None

    async def send(self, value: Any, channel: str | None = None) -> None:
        """Command; for a sleeping device it is queued until the next wake-up."""
        try:
            await self.wb_device.command(self.wb.id, value, channel)
        except WbSmarthomeError as err:
            raise HomeAssistantError(f"{self.wb.id}: {err}") from err


def attr(wb: WbEntity, key: str, default: Any = None) -> Any:
    return wb.attrs.get(key, default)


def enum_or_none(enum_cls: Any, value: str | None) -> Any:
    if value is None:
        return None
    try:
        return enum_cls(value)
    except ValueError:
        return None
