"""Firmware updates of WB Smarthome devices.

- ``update`` entities the device declares (state JSON like the MQTT update of Home Assistant)
- "Firmware": updates from a firmware manifest (options of the entry, protocol section 14).
  Home Assistant downloads and verifies the image and serves it to the device, which
  installs it with Sys.Update; sleeping devices at their next wake-up.
"""

from __future__ import annotations

from datetime import timedelta
import logging
from typing import Any

from homeassistant.components.update import UpdateDeviceClass, UpdateEntity, UpdateEntityFeature
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval

from . import WbSmarthomeConfigEntry
from .const import CONF_FIRMWARE_HEADER, CONF_FIRMWARE_URL, DOMAIN, FIRMWARE_SCAN_INTERVAL
from .entity import WbSmarthomeEntity, enum_or_none, setup_platform
from .firmware import async_get_firmware_server, firmware_url
from .lib.wb_smarthome import (
    FirmwareError,
    FirmwareManifest,
    WbSmarthomeDevice,
    WbSmarthomeError,
    download_firmware,
    fetch_manifest,
    is_newer,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: WbSmarthomeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_platform(entry, async_add_entities, ("update",), WbUpdate)
    if entry.options.get(CONF_FIRMWARE_URL):
        async_get_firmware_server(hass)          # serves the images to the devices
        async_add_entities([WbFirmwareUpdate(entry)])
    elif entry.runtime_data.info is not None:
        # Firmware updates switched off: remove the entity instead of leaving it unavailable
        registry = er.async_get(hass)
        if entity_id := registry.async_get_entity_id("update", DOMAIN, f"{entry.runtime_data.info.id}#firmware"):
            registry.async_remove(entity_id)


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


class WbFirmwareUpdate(UpdateEntity):
    """Firmware of the device from the manifest configured in the options."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_name = "Firmware update"
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_entity_category = EntityCategory.CONFIG
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL | UpdateEntityFeature.PROGRESS | UpdateEntityFeature.RELEASE_NOTES
    )

    def __init__(self, entry: WbSmarthomeConfigEntry) -> None:
        self._entry = entry
        self.wb_device: WbSmarthomeDevice = entry.runtime_data
        info = self.wb_device.info
        assert info is not None
        # "#" cannot occur in entity ids of the device: no clash with an entity "firmware"
        self._attr_unique_id = f"{info.id}#firmware"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, info.id)})
        self._manifest: FirmwareManifest | None = None
        self._token: str | None = None
        self._last_error: str | None = None

    @property
    def available(self) -> bool:
        return self.wb_device.available

    @property
    def installed_version(self) -> str | None:
        return self.wb_device.info.sw_version if self.wb_device.info else None

    @property
    def latest_version(self) -> str | None:
        m = self._manifest
        installed = self.installed_version
        if m is None or not m.matches(self.wb_device.info.model if self.wb_device.info else None):
            return installed
        return m.version if is_newer(m.version, installed) else installed

    @property
    def title(self) -> str | None:
        return self._manifest.project if self._manifest else None

    @property
    def release_summary(self) -> str | None:
        if self._manifest and self._manifest.release_notes:
            return self._manifest.release_notes[:255]
        return None

    @property
    def release_url(self) -> str | None:
        return self._manifest.release_url if self._manifest else None

    @property
    def in_progress(self) -> bool:
        p = self.wb_device.update_progress
        return p is not None and p.get("state") in ("queued", "downloading", "done")

    @property
    def update_percentage(self) -> int | None:
        p = self.wb_device.update_progress
        if p is None or p.get("state") != "downloading":
            return None
        return p.get("progress")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        p = self.wb_device.update_progress
        attrs: dict[str, Any] = {"update_state": p.get("state") if p else None}
        if self._last_error:
            attrs["last_error"] = self._last_error
        return attrs

    async def async_release_notes(self) -> str | None:
        return self._manifest.release_notes if self._manifest else None

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.wb_device.subscribe_update(self._on_progress))
        self.async_on_remove(self.wb_device.subscribe_availability(lambda _a: self.async_write_ha_state()))
        self.async_on_remove(
            async_track_time_interval(self.hass, self._async_check, timedelta(seconds=FIRMWARE_SCAN_INTERVAL))
        )
        self._entry.async_create_background_task(self.hass, self._async_check(), "wb_smarthome firmware check")

    @callback
    def _on_progress(self, progress: dict[str, Any] | None) -> None:
        if progress and progress.get("state") == "failed":
            self._last_error = progress.get("error") or "failed"
            _LOGGER.warning("Firmware update of %s failed: %s", self.wb_device.host, self._last_error)
        elif progress and progress.get("state") == "done":
            self._last_error = None
        if progress is None or progress.get("state") == "failed":
            self._withdraw()
        self.async_write_ha_state()

    def _withdraw(self) -> None:
        if self._token is not None:
            async_get_firmware_server(self.hass).withdraw(self._token)
            self._token = None

    async def _async_check(self, *_args: Any) -> None:
        """Read the manifest (periodically and before installing)."""
        try:
            self._manifest = await fetch_manifest(
                async_get_clientsession(self.hass),
                self._entry.options[CONF_FIRMWARE_URL],
                self._entry.options.get(CONF_FIRMWARE_HEADER),
            )
        except FirmwareError as err:
            _LOGGER.warning("Firmware manifest of %s: %s", self.wb_device.host, err)
            return
        if self.hass is not None and self.entity_id:
            self.async_write_ha_state()

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        await self._async_check()
        m = self._manifest
        info = self.wb_device.info
        if m is None:
            raise HomeAssistantError("The firmware manifest cannot be read")
        if info is None or not m.matches(info.model):
            raise HomeAssistantError(f"The manifest is for the model {m.model}, the device is a {info and info.model}")
        if version is not None and version != m.version:
            raise HomeAssistantError(f"Only version {m.version} of the manifest can be installed")
        try:
            image = await download_firmware(
                async_get_clientsession(self.hass), m, self._entry.options.get(CONF_FIRMWARE_HEADER)
            )
        except FirmwareError as err:
            raise HomeAssistantError(f"Firmware download: {err}") from err
        server = async_get_firmware_server(self.hass)
        self._withdraw()
        token = server.offer(image, m.sha256)
        url = firmware_url(self.hass, token)
        if url is None:
            server.withdraw(token)
            raise HomeAssistantError(
                "Home Assistant has no internal URL (Settings > System > Network): the device cannot download"
            )
        self._token = token
        self._last_error = None
        try:
            started = await self.wb_device.update_firmware(url, m.sha256, size=len(image), version=m.version)
        except WbSmarthomeError as err:
            self._withdraw()
            raise HomeAssistantError(f"{self.wb_device.host}: {err}") from err
        _LOGGER.info(
            "%s %s firmware %s", self.wb_device.host,
            "installs" if started else "installs at its next wake-up", m.version,
        )
        self.async_write_ha_state()
