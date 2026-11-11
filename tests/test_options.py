"""Configuration page (options flow): device settings and connection."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .conftest import setup_entry, wait_for


async def open_step(hass: HomeAssistant, entry, step: str):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert set(result["menu_options"]) == {"device", "firmware", "connection"}
    return await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": step})


async def test_device_settings_of_an_awake_device(hass: HomeAssistant, simulator) -> None:
    entry = await setup_entry(hass, simulator)
    result = await open_step(hass, entry, "device")
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "device"
    assert result["description_placeholders"]["name"] == "Simulator 001"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Kitchen", "api_token": "n3w", "restart": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert simulator.pending_name == "Kitchen" and simulator.reboots == 1
    assert entry.data[CONF_TOKEN] == "n3w"          # Home Assistant keeps access after the restart


async def test_nothing_changed_without_restart(hass: HomeAssistant, simulator) -> None:
    entry = await setup_entry(hass, simulator)
    result = await open_step(hass, entry, "device")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"restart": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert simulator.reboots == 0 and "Sys.SetConfig" not in simulator.wake_requests


async def test_device_settings_of_a_sleeping_device_are_queued(hass: HomeAssistant, simulator) -> None:
    simulator.info["sleep"] = 300
    entry = await setup_entry(hass, simulator)
    await simulator.go_to_sleep()
    await wait_for(lambda: not entry.runtime_data.connected)

    result = await open_step(hass, entry, "device")
    assert result["step_id"] == "device"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Garden", "wifi_ssid": "NewNet", "wifi_password": "pw", "restart": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    calls = entry.runtime_data.queued_calls
    assert calls["Sys.SetConfig"] == {"name": "Garden", "wifi": {"ssid": "NewNet", "password": "pw"}}
    assert "Sys.Reboot" in calls


async def test_connection(hass: HomeAssistant, simulator) -> None:
    entry = await setup_entry(hass, simulator)
    result = await open_step(hass, entry, "connection")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: 1}
    )
    assert result["errors"] == {"base": "cannot_connect"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: simulator.port, CONF_TOKEN: ""}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_PORT] == simulator.port and CONF_TOKEN not in entry.data
    await hass.async_block_till_done()
