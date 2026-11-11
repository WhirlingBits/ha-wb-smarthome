"""Overview page: WebSocket commands and registration of the sidebar page."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.wb_smarthome.panel import PANEL_URL_PATH, async_setup_panel

from .conftest import setup_entry, wait_for


async def test_devices_and_actions(hass: HomeAssistant, hass_ws_client, simulator) -> None:
    entry = await setup_entry(hass, simulator)
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": "wb_smarthome/devices"})
    result = (await client.receive_json())["result"]["devices"]
    assert len(result) == 1
    d = result[0]
    assert d["entry_id"] == entry.entry_id and d["state"] == "loaded"
    assert d["id"] == "simulator_001" and d["connected"] and d["available"]
    assert d["sleep"] == 0 and d["entities"] == len(entry.runtime_data.entities)
    assert d["web_ui"] == f"http://127.0.0.1:{simulator.port}/"
    assert d["device_id"] is not None and d["queued"] == []

    await client.send_json_auto_id({"type": "wb_smarthome/device_status", "entry_id": entry.entry_id})
    status = (await client.receive_json())["result"]
    assert status["firmware"]["version"] == "0.1.0"

    await client.send_json_auto_id({"type": "wb_smarthome/reboot", "entry_id": entry.entry_id})
    assert (await client.receive_json())["success"]
    assert simulator.reboots == 1

    await client.send_json_auto_id({"type": "wb_smarthome/reload", "entry_id": entry.entry_id})
    assert (await client.receive_json())["success"]

    await client.send_json_auto_id({"type": "wb_smarthome/device_status", "entry_id": "nope"})
    assert (await client.receive_json())["error"]["code"] == "not_found"


async def test_queue_of_a_sleeping_device(hass: HomeAssistant, hass_ws_client, simulator) -> None:
    simulator.info["sleep"] = 300
    entry = await setup_entry(hass, simulator)
    await simulator.go_to_sleep()
    await wait_for(lambda: not entry.runtime_data.connected)
    await hass.services.async_call("switch", "turn_on", {"entity_id": "switch.simulator_001_pump"}, blocking=True)

    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "wb_smarthome/devices"})
    d = (await client.receive_json())["result"]["devices"][0]
    assert not d["connected"] and d["available"] and d["sleep"] == 300
    assert d["queued"] == [{"entity": "pump", "channel": None, "value": "ON"}]

    await client.send_json_auto_id({"type": "wb_smarthome/reboot", "entry_id": entry.entry_id})
    assert (await client.receive_json())["error"]["code"] == "not_connected"

    await client.send_json_auto_id({"type": "wb_smarthome/clear_queue", "entry_id": entry.entry_id})
    assert (await client.receive_json())["success"]
    assert entry.runtime_data.queued_commands == {}


async def test_sidebar_page_is_registered(hass: HomeAssistant, socket_enabled) -> None:
    assert await async_setup_component(hass, "http", {})
    hass.config.components.add("frontend")
    with (
        patch("homeassistant.components.panel_custom.async_register_panel", new=AsyncMock()) as register,
        patch.object(hass.http, "async_register_static_paths", new=AsyncMock()) as static,
    ):
        await async_setup_panel(hass)
        await async_setup_panel(hass)          # only once
    register.assert_awaited_once()
    kwargs = register.await_args.kwargs
    assert kwargs["frontend_url_path"] == PANEL_URL_PATH
    assert kwargs["webcomponent_name"] == "wb-smarthome-panel"
    assert kwargs["require_admin"] is True
    assert kwargs["module_url"].startswith("/wb_smarthome_static/wb-smarthome-panel.js")
    static.assert_awaited_once()
    path = static.await_args.args[0][0].path
    assert path.endswith("frontend")


def test_safe_url() -> None:
    """Only http(s) URLs with a host reach the device registry and the overview page."""
    from custom_components.wb_smarthome.const import safe_url

    assert safe_url("http://192.168.1.5/") == "http://192.168.1.5/"
    assert safe_url("https://dev.local:8443/x") == "https://dev.local:8443/x"
    for bad in (None, "", "192.168.1.5", "javascript:alert(1)", "ftp://host/", "http://", "http://[bad"):
        assert safe_url(bad) is None, bad
