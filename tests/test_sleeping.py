"""Battery powered devices: setup while awake, hub connection on wake-up, queued commands."""

from __future__ import annotations

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, CONF_HOST, CONF_PORT, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from wb_smarthome.simulator import Simulator

from custom_components.wb_smarthome.const import CONF_HUB_TOKEN, DOMAIN, HUB_PATH
from custom_components.wb_smarthome.hub_support import async_get_hub

from .conftest import wait_for


@pytest.fixture
async def hub_base_url(hass: HomeAssistant, hass_client_no_auth, socket_enabled) -> str:
    """Serve the HTTP server of Home Assistant on a real port and make it the internal URL."""
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "websocket_api", {})
    # The test server freezes the router when it starts (Home Assistant itself does not): register first
    async_get_hub(hass)
    client = await hass_client_no_auth()
    base = str(client.make_url("")).rstrip("/")
    await hass.config.async_update(internal_url=base)
    return base


@pytest.fixture
async def sleeper(socket_enabled):
    sim = Simulator(sleep=300)
    await sim.start("127.0.0.1", 0)
    yield sim
    await sim.stop()


async def add_sleeping_device(hass: HomeAssistant, sim: Simulator):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "127.0.0.1", CONF_PORT: sim.port}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await sim.go_to_sleep()
    return result["result"]


async def test_setup_configures_the_hub_connection(hass: HomeAssistant, hub_base_url, sleeper) -> None:
    entry = await add_sleeping_device(hass, sleeper)
    assert entry.state is ConfigEntryState.LOADED
    assert len(entry.data[CONF_HUB_TOKEN]) > 20
    assert sleeper.hub["server"] == hub_base_url.replace("http://", "ws://") + HUB_PATH
    assert sleeper.hub["token"] == entry.data[CONF_HUB_TOKEN]
    # the device sleeps: entities exist with their values and are available
    state = hass.states.get("sensor.simulator_001_temperature")
    assert state.state == "21.5"
    assert hass.states.get("switch.simulator_001_pump").state == "off"


async def test_wake_up_updates_and_delivers_commands(hass: HomeAssistant, hub_base_url, sleeper) -> None:
    await add_sleeping_device(hass, sleeper)

    # command while the device sleeps: queued, delivered at the next wake-up
    await hass.services.async_call(
        "switch", "turn_on", {ATTR_ENTITY_ID: "switch.simulator_001_pump"}, blocking=True
    )
    assert sleeper.commands == []
    sleeper.states[("temperature", None)] = "18.2"

    await sleeper.wake("timer")
    assert sleeper.commands == [("pump", None, "ON")]
    assert sleeper.wake_requests[-1] == "Device.Sleep"
    await wait_for(lambda: hass.states.get("switch.simulator_001_pump").state == STATE_ON)
    await wait_for(lambda: hass.states.get("sensor.simulator_001_temperature").state == "18.2")


async def test_event_that_woke_the_device(hass: HomeAssistant, hub_base_url, sleeper) -> None:
    await add_sleeping_device(hass, sleeper)
    await sleeper.wake("event", events=[("remote", "press")])
    await wait_for(lambda: hass.states.get("event.simulator_001_remote").attributes.get("event_type") == "press")


async def test_restart_of_home_assistant_while_the_device_sleeps(hass: HomeAssistant, hub_base_url, sleeper) -> None:
    entry = await add_sleeping_device(hass, sleeper)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    # loaded from the stored snapshot without reaching the device
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.simulator_001_temperature").state == "21.5"
    assert hass.states.get("switch.simulator_001_pump").state != STATE_UNAVAILABLE
    await sleeper.wake("timer")
    assert sleeper.wake_requests[-1] == "Device.Sleep"


async def test_forged_token_is_rejected(hass: HomeAssistant, hub_base_url, sleeper) -> None:
    await add_sleeping_device(hass, sleeper)
    sleeper.states[("temperature", None)] = "99"
    sleeper.hub["token"] = "forged"
    await sleeper.wake("timer", max_awake=3)
    assert hass.states.get("sensor.simulator_001_temperature").state == "21.5"
