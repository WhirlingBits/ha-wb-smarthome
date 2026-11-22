"""The WB Smarthome integration: Whirlingbits devices over the local API.

Always-on devices: Home Assistant connects to the device (local push).
Sleeping (battery) devices: the device connects to Home Assistant on every
wake-up (hub connection, protocol section 13); in between the entities keep
their last values and commands are queued until the next wake-up.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .const import (
    CONF_DISPLAY,
    CONF_FIRMWARE_HEADER,
    CONF_FIRMWARE_URL,
    CONF_HUB_TOKEN,
    DOMAIN,
    SAVE_DELAY,
    STORAGE_VERSION,
    safe_url,
)
from .display_sync import DisplaySync
from .hub_support import async_configure_hub, async_get_hub
from .panel import async_setup_panel
from .lib.wb_smarthome import InvalidAuth, WbSmarthomeDevice, WbSmarthomeError

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.COVER,
    Platform.DATE,
    Platform.DATETIME,
    Platform.EVENT,
    Platform.FAN,
    Platform.LIGHT,
    Platform.LOCK,
    Platform.NUMBER,
    Platform.SCENE,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SIREN,
    Platform.SWITCH,
    Platform.TEXT,
    Platform.TIME,
    Platform.UPDATE,
    Platform.VALVE,
]

type WbSmarthomeConfigEntry = ConfigEntry[WbSmarthomeDevice]


def device_store(hass: HomeAssistant, device_id: str) -> Store:
    """Last info, entities and states of a device (needed while a sleeping device sleeps)."""
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.{device_id}")


async def async_setup_entry(hass: HomeAssistant, entry: WbSmarthomeConfigEntry) -> bool:
    """Connect to the device (or wait for a sleeping one) and create its entities."""
    await async_setup_panel(hass)
    device = WbSmarthomeDevice(
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        entry.data.get(CONF_TOKEN),
        session=async_get_clientsession(hass),
    )
    store = device_store(hass, entry.unique_id or entry.entry_id)
    snapshot = await store.async_load()
    if snapshot:
        device.restore(snapshot)

    known_sleeper = bool(device.info and device.info.sleeping and device.entities)
    device.auto_sleep = False  # configure the hub first
    if known_sleeper:
        # Do not try to reach it: it connects to us (hub) or announces itself (mDNS) when it wakes up
        _LOGGER.debug("%s sleeps, waiting for its next wake-up", device.info.id)
    else:
        try:
            await device.connect()
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except WbSmarthomeError as err:
            raise ConfigEntryNotReady(f"{entry.data[CONF_HOST]}: {err}") from err

    info = device.info
    assert info is not None
    hub_token = entry.data.get(CONF_HUB_TOKEN)
    if info.sleeping and hub_token:
        async_get_hub(hass).register(device, token=hub_token, device_id=entry.unique_id or info.id)
        if device.connected:
            await async_configure_hub(hass, device, hub_token)
    device.auto_sleep = True
    if device.connected and info.sleeping:
        try:
            await device.sleep()  # done: let it save energy
        except WbSmarthomeError:
            pass

    entry.runtime_data = device
    registry_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, info.id)},
        connections={(dr.CONNECTION_NETWORK_MAC, info.mac)} if info.mac else set(),
        name=info.name,
        manufacturer=info.manufacturer,
        model=info.model,
        serial_number=info.serial,
        sw_version=info.sw_version,
        hw_version=info.hw_version,
        configuration_url=safe_url(info.configuration_url),
    )

    @callback
    def _save(*_args: object) -> None:
        store.async_delay_save(device.snapshot, SAVE_DELAY)

    @callback
    def _version_check(*_args: object) -> None:
        # After a firmware update: the device reports its new version on (re)connect or wake-up
        current = device.info.sw_version if device.info else None
        reg = dr.async_get(hass)
        known = reg.async_get(registry_device.id)
        if known is not None and current and known.sw_version != current:
            _LOGGER.info("%s runs firmware %s now", info.id, current)
            reg.async_update_device(known.id, sw_version=current)

    firmware_options = (entry.options.get(CONF_FIRMWARE_URL), entry.options.get(CONF_FIRMWARE_HEADER))
    display = DisplaySync(hass, entry, device)

    async def _options_updated(hass: HomeAssistant, updated: WbSmarthomeConfigEntry) -> None:
        if (updated.options.get(CONF_FIRMWARE_URL), updated.options.get(CONF_FIRMWARE_HEADER)) != firmware_options:
            hass.config_entries.async_schedule_reload(updated.entry_id)
            return
        if updated.options.get(CONF_DISPLAY) != display.config:
            await display.async_set_config(updated.options.get(CONF_DISPLAY))

    @callback
    def _device_changed() -> None:
        # New entity list (firmware update, new registration): save it and set up again
        _LOGGER.debug("%s changed its entities, reloading", info.id)
        hass.async_create_task(store.async_save(device.snapshot()))
        hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(device.subscribe_state(_save))
    entry.async_on_unload(device.subscribe_availability(_save))
    entry.async_on_unload(device.subscribe_availability(_version_check))
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    entry.async_on_unload(device.subscribe_device(_device_changed))
    await store.async_save(device.snapshot())
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Displays: layout and values; devices without Display.* are left alone
    display.start()
    entry.async_on_unload(display.stop)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WbSmarthomeConfigEntry) -> bool:
    """Unload the entities and close the connection."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        device = entry.runtime_data
        async_get_hub(hass).unregister(entry.unique_id or (device.info.id if device.info else ""))
        await device_store(hass, entry.unique_id or entry.entry_id).async_save(device.snapshot())
        await device.disconnect()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget the stored device data."""
    await device_store(hass, entry.unique_id or entry.entry_id).async_remove()
