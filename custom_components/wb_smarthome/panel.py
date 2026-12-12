"""Overview page "WB Smarthome" in the sidebar of Home Assistant.

The page (frontend/wb-smarthome-panel.js) lists all devices of the
integration and talks to Home Assistant over these WebSocket commands
(administrators only):

    wb_smarthome/devices                    all devices with connection, sleep and queue state
    wb_smarthome/device_status {entry_id}   Sys.GetStatus of an awake device
    wb_smarthome/reboot        {entry_id}   Sys.Reboot
    wb_smarthome/clear_queue   {entry_id}   drop the commands queued for a sleeping device
    wb_smarthome/reload        {entry_id}   reload the config entry
    wb_smarthome/display_get   {entry_id}   layout stored on a display, its limits and widget catalog
    wb_smarthome/display_save  {entry_id, layout}   check and store an edited layout on the display

The layout editor of a display (frontend/wb-display-editor.js) is a view of the same page.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.loader import async_get_integration

from .const import CONF_HUB_TOKEN, DOMAIN, safe_url
from .display_sync import LayoutChanged, check_config, get_display_sync, normalize_layout
from .lib.wb_smarthome import RpcError, WbSmarthomeDevice, WbSmarthomeError
from .lib.wb_smarthome.display import ACTIONS, MAX_GRID, WIDGETS, LayoutError

_LOGGER = logging.getLogger(__name__)

PANEL_URL_PATH = "wb-smarthome"
PANEL_COMPONENT = "wb-smarthome-panel"
STATIC_URL = "/wb_smarthome_static"
DATA_PANEL = "panel"


async def async_setup_panel(hass: HomeAssistant) -> None:
    """Register the WebSocket commands and the sidebar page (once)."""
    data = hass.data.setdefault(DOMAIN, {})
    if data.get(DATA_PANEL):
        return
    data[DATA_PANEL] = True
    for command in (ws_devices, ws_device_status, ws_reboot, ws_clear_queue, ws_reload, ws_display_get,
                    ws_display_save):
        websocket_api.async_register_command(hass, command)

    if "frontend" not in hass.config.components:
        _LOGGER.debug("Frontend not loaded: no sidebar page")
        return
    from homeassistant.components import panel_custom  # noqa: PLC0415 - only with the frontend

    version = (await async_get_integration(hass, DOMAIN)).version or "0"   # cache busting of the page
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), cache_headers=False)]
    )
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_COMPONENT,
        sidebar_title="WB Smarthome",
        sidebar_icon="mdi:home-automation",
        module_url=f"{STATIC_URL}/{PANEL_COMPONENT}.js?v={version}",
        require_admin=True,
    )


@callback
def _entries(hass: HomeAssistant) -> list[Any]:
    return hass.config_entries.async_entries(DOMAIN)


def _device_summary(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    device: WbSmarthomeDevice | None = getattr(entry, "runtime_data", None) if entry.state is ConfigEntryState.LOADED else None
    summary: dict[str, Any] = {
        "entry_id": entry.entry_id,
        "title": entry.title,
        "state": entry.state.value,
        "host": entry.data.get(CONF_HOST),
        "port": entry.data.get(CONF_PORT),
        "hub": bool(entry.data.get(CONF_HUB_TOKEN)),
        "device_id": None,
        "display": False,
    }
    if device is None or device.info is None:
        return summary
    info = device.info
    ha_device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, info.id)})
    battery = next(
        (device.state(e.id) for e in device.entities.values() if e.device_class == "battery" and e.type == "sensor"),
        None,
    )
    port = entry.data.get(CONF_PORT) or 80
    firmware_entity = er.async_get(hass).async_get_entity_id("update", DOMAIN, f"{info.id}#firmware")
    firmware_state = hass.states.get(firmware_entity) if firmware_entity else None
    latest = firmware_state.attributes.get("latest_version") if firmware_state else None
    summary.update(
        {
            "device_id": ha_device.id if ha_device else None,
            "id": info.id,
            "name": info.name,
            "model": info.model,
            "manufacturer": info.manufacturer,
            "sw_version": info.sw_version,
            "mac": info.mac,
            "web_ui": safe_url(info.configuration_url) or f"http://{device.host}{'' if port == 80 else f':{port}'}/",
            "display": bool((sync := get_display_sync(hass, entry.entry_id)) and sync.info),
            "connected": device.connected,
            "available": device.available,
            "sleep": info.sleep,
            "last_seen": device.last_seen,
            "battery": battery,
            "entities": len(device.entities),
            "firmware_latest": latest,
            "update": device.update_progress,
            "queued": [
                {"entity": i, "channel": c, "value": v if isinstance(v, (str, int, float, bool)) else str(v)}
                for (i, c), v in device.queued_commands.items()
            ],
        }
    )
    return summary


def _device(hass: HomeAssistant, entry_id: str) -> tuple[Any, WbSmarthomeDevice | None]:
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        return None, None
    device = getattr(entry, "runtime_data", None) if entry.state is ConfigEntryState.LOADED else None
    return entry, device


@websocket_api.websocket_command({vol.Required("type"): "wb_smarthome/devices"})
@websocket_api.require_admin
@callback
def ws_devices(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    connection.send_result(msg["id"], {"devices": [_device_summary(hass, e) for e in _entries(hass)]})


@websocket_api.websocket_command({vol.Required("type"): "wb_smarthome/device_status", vol.Required("entry_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_device_status(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    entry, device = _device(hass, msg["entry_id"])
    if device is None:
        connection.send_error(msg["id"], "not_found", "Device not loaded")
        return
    if not device.connected:
        connection.send_error(msg["id"], "asleep", "The device is not connected (asleep)")
        return
    try:
        connection.send_result(msg["id"], await device.get_status())
    except WbSmarthomeError as err:
        connection.send_error(msg["id"], "device_error", str(err))


@websocket_api.websocket_command({vol.Required("type"): "wb_smarthome/reboot", vol.Required("entry_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_reboot(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    entry, device = _device(hass, msg["entry_id"])
    if device is None or not device.connected:
        connection.send_error(msg["id"], "not_connected", "The device is not connected")
        return
    try:
        await device.reboot()
    except WbSmarthomeError as err:
        connection.send_error(msg["id"], "device_error", str(err))
        return
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "wb_smarthome/clear_queue", vol.Required("entry_id"): str})
@websocket_api.require_admin
@callback
def ws_clear_queue(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    entry, device = _device(hass, msg["entry_id"])
    if device is None:
        connection.send_error(msg["id"], "not_found", "Device not loaded")
        return
    device.clear_queue()
    connection.send_result(msg["id"])


@websocket_api.websocket_command({vol.Required("type"): "wb_smarthome/reload", vol.Required("entry_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_reload(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], "not_found", "Unknown entry")
        return
    await hass.config_entries.async_reload(entry.entry_id)
    connection.send_result(msg["id"])


# ---------------------------------------------------------------------------
# Layout editor of a display
# ---------------------------------------------------------------------------
@websocket_api.websocket_command({vol.Required("type"): "wb_smarthome/display_get", vol.Required("entry_id"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_display_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    sync = get_display_sync(hass, msg["entry_id"])
    if sync is None or sync.info is None:
        connection.send_error(msg["id"], "not_display", "Not a display, or not connected yet")
        return
    try:
        await sync.async_refresh()  # the editor starts from what the device has now
    except WbSmarthomeError:
        pass  # not reachable: the last known layout, saving tells
    info = sync.info
    if info is None:
        connection.send_error(msg["id"], "not_display", "Not a display")
        return
    catalog = info.get("widgets") or {name: {"fields": list(w["fields"]), "controls": list(w["controls"])}
                                      for name, w in WIDGETS.items()}
    connection.send_result(msg["id"], {
        "layout": {k: v for k, v in (sync.layout or {}).items() if k != "version"},
        "version": (sync.layout or {}).get("version", 0),
        "info": {k: info.get(k) for k in ("kind", "touch", "width", "height", "max_pages", "max_widgets_per_page",
                                          "max_grid", "board") if k in info} | {"max_grid": info.get("max_grid", MAX_GRID)},
        "widgets": catalog,
        "actions": list(info.get("actions") or ACTIONS),
    })


@websocket_api.websocket_command({vol.Required("type"): "wb_smarthome/display_save", vol.Required("entry_id"): str,
                                  vol.Required("layout"): dict, vol.Optional("version"): int})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_display_save(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    sync = get_display_sync(hass, msg["entry_id"])
    if sync is None:
        connection.send_error(msg["id"], "not_display", "Not a display")
        return
    layout = normalize_layout(msg["layout"])
    try:
        check_config(hass, layout, sync.info)
        await sync.async_write_layout(layout, msg.get("version"))
    except LayoutChanged as err:
        connection.send_error(msg["id"], "layout_changed", str(err))
        return
    except LayoutError as err:
        connection.send_error(msg["id"], "invalid_layout", str(err))
        return
    except RpcError as err:
        connection.send_error(msg["id"], "invalid_layout", err.message)
        return
    except WbSmarthomeError as err:
        connection.send_error(msg["id"], "device_error", str(err))
        return
    connection.send_result(msg["id"], {"layout": {k: v for k, v in (sync.layout or {}).items() if k != "version"},
                                       "version": (sync.layout or {}).get("version", 0)})
