"""Firmware updates from a manifest: options, update entity, Home Assistant serves the image."""

from __future__ import annotations

import hashlib

import pytest
from aiohttp import web
from homeassistant import config_entries
from homeassistant.const import ATTR_ENTITY_ID, CONF_HOST, CONF_PORT, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from wb_smarthome.simulator import Simulator

from custom_components.wb_smarthome.const import CONF_FIRMWARE_HEADER, CONF_FIRMWARE_URL, DOMAIN
from custom_components.wb_smarthome.firmware import async_get_firmware_server
from custom_components.wb_smarthome.hub_support import async_get_hub

from .conftest import setup_entry, wait_for

IMAGE = bytes([0xE9]) + b"\x01" * 50000
SHA = hashlib.sha256(IMAGE).hexdigest()
ENTITY = "update.simulator_001_firmware_update"


@pytest.fixture
async def ha_url(hass: HomeAssistant, hass_client_no_auth, socket_enabled) -> str:
    """HTTP server of Home Assistant on a real port as internal URL (the device downloads from it)."""
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "websocket_api", {})
    # The test server freezes the router when it starts: register the views first
    async_get_hub(hass)
    async_get_firmware_server(hass)
    client = await hass_client_no_auth()
    base = str(client.make_url("")).rstrip("/")
    await hass.config.async_update(internal_url=base)
    return base


@pytest.fixture
async def registry(socket_enabled):
    """Package registry with a manifest that needs a header, like GitLab."""
    state = {"version": "0.2.0", "model": None}

    async def manifest(request: web.Request) -> web.Response:
        if request.headers.get("PRIVATE-TOKEN") != "secret":
            return web.Response(status=401)
        data = {"format": 1, "project": "simulator", "version": state["version"], "url": "fw.bin",
                "sha256": SHA, "size": len(IMAGE), "release_notes": "Better things"}
        if state["model"]:
            data["model"] = state["model"]
        return web.json_response(data)

    async def image(request: web.Request) -> web.Response:
        if request.headers.get("PRIVATE-TOKEN") != "secret":
            return web.Response(status=401)
        return web.Response(body=IMAGE)

    app = web.Application()
    app.router.add_get("/fw/manifest.json", manifest)
    app.router.add_get("/fw/fw.bin", image)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # noqa: SLF001
    yield f"http://127.0.0.1:{port}/fw/manifest.json", state
    await runner.cleanup()


async def configure_firmware(hass: HomeAssistant, entry, url: str, header: str | None):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "firmware"})
    assert result["step_id"] == "firmware"
    data = {CONF_FIRMWARE_URL: url}
    if header is not None:
        data[CONF_FIRMWARE_HEADER] = header
    return await hass.config_entries.options.async_configure(result["flow_id"], data)


async def test_options_check_the_manifest(hass: HomeAssistant, ha_url, registry, simulator) -> None:
    url, state = registry
    entry = await setup_entry(hass, simulator)
    assert hass.states.get(ENTITY) is None

    result = await configure_firmware(hass, entry, url, None)
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "firmware_manifest"}
    state["model"] = "Other"
    result = await configure_firmware(hass, entry, url, "PRIVATE-TOKEN: secret")
    assert result["errors"] == {"base": "firmware_model"}
    state["model"] = "Simulator"
    result = await configure_firmware(hass, entry, url, "PRIVATE-TOKEN: secret")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_FIRMWARE_URL: url, CONF_FIRMWARE_HEADER: "PRIVATE-TOKEN: secret"}
    await hass.async_block_till_done()

    await wait_for(lambda: hass.states.get(ENTITY) is not None and hass.states.get(ENTITY).state == STATE_ON)
    st = hass.states.get(ENTITY)
    assert st.attributes["installed_version"] == "0.1.0" and st.attributes["latest_version"] == "0.2.0"
    assert st.attributes["release_summary"] == "Better things"

    # empty address: no firmware updates any more
    result = await configure_firmware(hass, entry, "", None)
    assert result["type"] is FlowResultType.CREATE_ENTRY and entry.options == {}
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY) is None


async def test_install_always_on_device(hass: HomeAssistant, ha_url, registry, simulator, monkeypatch) -> None:
    monkeypatch.setattr("custom_components.wb_smarthome.lib.wb_smarthome.device.RECONNECT_DELAYS", (0.05,))
    url, _ = registry
    entry = await setup_entry(hass, simulator)
    await configure_firmware(hass, entry, url, "PRIVATE-TOKEN: secret")
    await hass.async_block_till_done()
    await wait_for(lambda: hass.states.get(ENTITY) is not None and hass.states.get(ENTITY).state == STATE_ON)

    await hass.services.async_call("update", "install", {ATTR_ENTITY_ID: ENTITY}, blocking=True)
    # the simulator downloads from Home Assistant, checks SHA-256 and size, restarts with 0.2.0
    await wait_for(lambda: simulator.reboots == 1, 5)
    params = simulator.updates[0]
    assert params["url"].startswith(ha_url + "/api/wb_smarthome/firmware/")
    assert params["sha256"] == SHA and params["size"] == len(IMAGE) and params["version"] == "0.2.0"
    assert async_get_firmware_server(hass).downloads == 1

    await wait_for(lambda: hass.states.get(ENTITY).state == STATE_OFF, 5)
    assert hass.states.get(ENTITY).attributes["installed_version"] == "0.2.0"
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "simulator_001")})
    assert device.sw_version == "0.2.0"
    # the link of the image is withdrawn after the update
    async with __import__("aiohttp").ClientSession() as session, session.get(params["url"]) as resp:
        assert resp.status == 404


async def test_install_sleeping_device_at_next_wake(hass: HomeAssistant, ha_url, registry, socket_enabled) -> None:
    url, _ = registry
    sim = Simulator(sleep=300)
    await sim.start("127.0.0.1", 0)
    try:
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: sim.port}
        )
        entry = result["result"]
        await hass.async_block_till_done()
        await sim.go_to_sleep()
        await configure_firmware(hass, entry, url, "PRIVATE-TOKEN: secret")
        await hass.async_block_till_done()
        await wait_for(lambda: hass.states.get(ENTITY) is not None and hass.states.get(ENTITY).state == STATE_ON)

        await hass.services.async_call("update", "install", {ATTR_ENTITY_ID: ENTITY}, blocking=True)
        st = hass.states.get(ENTITY)
        assert st.attributes["in_progress"] is True and st.attributes["update_state"] == "queued"

        await sim.wake("timer")                       # downloads from Home Assistant and restarts
        assert sim.reboots == 1 and sim.info["sw_version"] == "0.2.0"
        await sim.wake("timer")                       # NotifyWake carries the new version
        await wait_for(lambda: hass.states.get(ENTITY).attributes["installed_version"] == "0.2.0")
        assert hass.states.get(ENTITY).state == STATE_OFF
        device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "simulator_001")})
        assert device.sw_version == "0.2.0"
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await sim.stop()


def test_server_tokens_expire(monkeypatch) -> None:
    from custom_components.wb_smarthome.firmware import FirmwareServer

    server = FirmwareServer()
    token = server.offer(IMAGE, SHA, ttl=-1)
    assert server.get(token) is None and server._images == {}  # noqa: SLF001
    token = server.offer(IMAGE, SHA)
    assert server.get(token) == IMAGE and server.get("guess") is None
    server.withdraw(token)
    assert server.get(token) is None
