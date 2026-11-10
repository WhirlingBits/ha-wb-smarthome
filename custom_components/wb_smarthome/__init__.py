"""The WB Smarthome integration: Whirlingbits devices over the local API."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from .lib.wb_smarthome import InvalidAuth, WbSmarthomeDevice, WbSmarthomeError

from .const import DOMAIN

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


async def async_setup_entry(hass: HomeAssistant, entry: WbSmarthomeConfigEntry) -> bool:
    """Connect to the device and create its entities."""
    device = WbSmarthomeDevice(
        entry.data[CONF_HOST],
        entry.data[CONF_PORT],
        entry.data.get(CONF_TOKEN),
        session=async_get_clientsession(hass),
    )
    try:
        await device.connect()
    except InvalidAuth as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except WbSmarthomeError as err:
        raise ConfigEntryNotReady(f"{entry.data[CONF_HOST]}: {err}") from err

    entry.runtime_data = device
    info = device.info
    assert info is not None
    dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, info.id)},
        connections={(dr.CONNECTION_NETWORK_MAC, info.mac)} if info.mac else set(),
        name=info.name,
        manufacturer=info.manufacturer,
        model=info.model,
        serial_number=info.serial,
        sw_version=info.sw_version,
        hw_version=info.hw_version,
        configuration_url=info.configuration_url,
    )

    @callback
    def _device_changed() -> None:
        # New entity list (firmware update, new registration): set up again
        _LOGGER.debug("%s changed its entities, reloading", info.id)
        hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(device.subscribe_device(_device_changed))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: WbSmarthomeConfigEntry) -> bool:
    """Unload the entities and close the connection."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.disconnect()
    return unloaded
