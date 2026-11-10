"""Setup, entities, commands and notifications against the simulator."""

from __future__ import annotations

import json

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from wb_smarthome.simulator import load_default_device

from custom_components.wb_smarthome.const import DOMAIN

from .conftest import setup_entry, wait_for


async def test_setup_creates_device_and_entities(hass: HomeAssistant, simulator) -> None:
    entry = await setup_entry(hass, simulator)
    assert entry.state is ConfigEntryState.LOADED

    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "simulator_001")})
    assert device is not None
    assert device.model == "Simulator" and device.manufacturer == "Whirlingbits"
    assert device.sw_version == "0.1.0"

    assert hass.states.get("sensor.simulator_001_temperature").state == "21.5"
    assert hass.states.get("sensor.simulator_001_temperature").attributes["unit_of_measurement"] == "°C"
    assert hass.states.get("binary_sensor.simulator_001_leak").state == "off"
    assert hass.states.get("switch.simulator_001_pump").state == "off"
    assert hass.states.get("select.simulator_001_mode").state == "eco"
    assert hass.states.get("number.simulator_001_target_temperature").state == "24.0"
    assert hass.states.get("text.simulator_001_label").state == "Living room"
    assert hass.states.get("light.simulator_001_light").state == "off"
    assert hass.states.get("cover.simulator_001_shutter").state == "open"
    assert hass.states.get("cover.simulator_001_shutter").attributes["current_position"] == 100
    climate = hass.states.get("climate.simulator_001_thermostat")
    assert climate.state == "heat"
    assert climate.attributes["temperature"] == 21
    assert climate.attributes["current_temperature"] == 20.5
    assert climate.attributes["hvac_action"] == "heating"
    assert hass.states.get("update.simulator_001_firmware").state == "off"
    assert hass.states.get("button.simulator_001_restart") is not None
    assert hass.states.get("event.simulator_001_button_1") is not None

    registry = er.async_get(hass)
    assert registry.async_get("sensor.simulator_001_signal_strength").entity_category == "diagnostic"
    assert registry.async_get("switch.simulator_001_pump").unique_id == "simulator_001_pump"


async def test_commands(hass: HomeAssistant, simulator) -> None:
    await setup_entry(hass, simulator)

    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: "switch.simulator_001_pump"}, blocking=True)
    await wait_for(lambda: hass.states.get("switch.simulator_001_pump").state == STATE_ON)
    assert simulator.commands[-1] == ("pump", None, "ON")

    await hass.services.async_call(
        "select", "select_option", {ATTR_ENTITY_ID: "select.simulator_001_mode", "option": "boost"}, blocking=True
    )
    await wait_for(lambda: hass.states.get("select.simulator_001_mode").state == "boost")

    await hass.services.async_call(
        "number", "set_value", {ATTR_ENTITY_ID: "number.simulator_001_target_temperature", "value": 22.5}, blocking=True
    )
    await wait_for(lambda: hass.states.get("number.simulator_001_target_temperature").state == "22.5")

    await hass.services.async_call(
        "climate", "set_temperature", {ATTR_ENTITY_ID: "climate.simulator_001_thermostat", "temperature": 23}, blocking=True
    )
    await wait_for(lambda: hass.states.get("climate.simulator_001_thermostat").attributes["temperature"] == 23)
    await hass.services.async_call(
        "climate", "set_hvac_mode", {ATTR_ENTITY_ID: "climate.simulator_001_thermostat", "hvac_mode": "off"}, blocking=True
    )
    await wait_for(lambda: hass.states.get("climate.simulator_001_thermostat").state == "off")

    await hass.services.async_call(
        "light", "turn_on", {ATTR_ENTITY_ID: "light.simulator_001_light", "brightness": 50}, blocking=True
    )
    await wait_for(lambda: hass.states.get("light.simulator_001_light").state == STATE_ON)
    assert hass.states.get("light.simulator_001_light").attributes["brightness"] == 50
    assert json.loads(simulator.commands[-1][2]) == {"state": "ON", "brightness": 50}

    await hass.services.async_call(
        "cover", "set_cover_position", {ATTR_ENTITY_ID: "cover.simulator_001_shutter", "position": 0}, blocking=True
    )
    await wait_for(lambda: hass.states.get("cover.simulator_001_shutter").state == "closed")
    assert simulator.commands[-1] == ("shutter", "position", "0")

    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: "button.simulator_001_restart"}, blocking=True)
    assert simulator.commands[-1] == ("restart", None, "PRESS")

    await hass.services.async_call(
        "text", "set_value", {ATTR_ENTITY_ID: "text.simulator_001_label", "value": "Kitchen"}, blocking=True
    )
    await wait_for(lambda: hass.states.get("text.simulator_001_label").state == "Kitchen")


async def test_device_pushes_states_and_events(hass: HomeAssistant, simulator) -> None:
    await setup_entry(hass, simulator)

    await simulator.set_state("temperature", "23.4")
    await wait_for(lambda: hass.states.get("sensor.simulator_001_temperature").state == "23.4")

    await simulator.set_state("leak", "ON")
    await wait_for(lambda: hass.states.get("binary_sensor.simulator_001_leak").state == STATE_ON)

    await simulator.fire_event("remote", "hold")
    await wait_for(lambda: hass.states.get("event.simulator_001_remote").attributes.get("event_type") == "hold")

    await simulator.fire_event("button_1", "trigger")
    await wait_for(
        lambda: hass.states.get("event.simulator_001_button_1").attributes.get("event_type") == "button_short_press"
    )

    await simulator.set_state("firmware", '{"installed_version":"0.1.0","latest_version":"0.2.0"}')
    await wait_for(lambda: hass.states.get("update.simulator_001_firmware").state == STATE_ON)


async def test_unavailable_when_device_goes_away(hass: HomeAssistant, simulator) -> None:
    await setup_entry(hass, simulator)
    await simulator.stop()
    await wait_for(lambda: hass.states.get("switch.simulator_001_pump").state == STATE_UNAVAILABLE)


async def test_reload_when_entities_change(hass: HomeAssistant, simulator) -> None:
    entry = await setup_entry(hass, simulator)
    entities = [e for e in load_default_device()["entities"] if e["id"] != "pump"]
    await simulator.replace_entities(entities)
    await wait_for(lambda: hass.states.get("switch.simulator_001_pump").state == STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.simulator_001_temperature") is not None


async def test_setup_retries_when_unreachable(hass: HomeAssistant, simulator) -> None:
    await simulator.stop()
    entry = await setup_entry_expect_fail(hass, simulator.port)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_wrong_token_starts_reauth(hass: HomeAssistant, simulator) -> None:
    simulator.token = "secret"
    entry = await setup_entry_expect_fail(hass, simulator.port, token="wrong")
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_unload(hass: HomeAssistant, simulator) -> None:
    entry = await setup_entry(hass, simulator)
    device = entry.runtime_data
    assert device.connected
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert not device.connected
    assert not simulator.clients


async def setup_entry_expect_fail(hass: HomeAssistant, port: int, token: str | None = None):
    from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    data = {CONF_HOST: "127.0.0.1", CONF_PORT: port}
    if token:
        data[CONF_TOKEN] = token
    entry = MockConfigEntry(domain=DOMAIN, unique_id="simulator_001", data=data)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
