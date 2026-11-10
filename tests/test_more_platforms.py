"""fan, lock, valve, siren, scene, date, time, datetime against the simulator."""

from __future__ import annotations

from datetime import UTC, datetime

from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant

from .conftest import setup_entry, wait_for


async def call(hass: HomeAssistant, domain: str, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(domain, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True)


async def test_fan(hass: HomeAssistant, simulator) -> None:
    await setup_entry(hass, simulator)
    fan = "fan.simulator_001_fan"
    state = hass.states.get(fan)
    assert state.state == STATE_OFF
    assert state.attributes["percentage"] == 50
    assert state.attributes["preset_modes"] == ["eco", "sleep"]
    assert state.attributes["oscillating"] is False

    await call(hass, "fan", "turn_on", fan, percentage=75)
    await wait_for(lambda: hass.states.get(fan).state == STATE_ON and hass.states.get(fan).attributes["percentage"] == 75)
    await call(hass, "fan", "set_preset_mode", fan, preset_mode="sleep")
    await wait_for(lambda: hass.states.get(fan).attributes["preset_mode"] == "sleep")
    await call(hass, "fan", "oscillate", fan, oscillating=True)
    await wait_for(lambda: hass.states.get(fan).attributes["oscillating"] is True)
    assert simulator.commands[-1] == ("fan", "oscillation", "oscillate_on")


async def test_lock(hass: HomeAssistant, simulator) -> None:
    await setup_entry(hass, simulator)
    lock = "lock.simulator_001_door_lock"
    assert hass.states.get(lock).state == "locked"
    await call(hass, "lock", "unlock", lock)
    await wait_for(lambda: hass.states.get(lock).state == "unlocked")
    await call(hass, "lock", "open", lock)
    await wait_for(lambda: hass.states.get(lock).state == "open")
    assert simulator.commands[-1] == ("door_lock", None, "OPEN")


async def test_valve(hass: HomeAssistant, simulator) -> None:
    await setup_entry(hass, simulator)
    valve = "valve.simulator_001_water_valve"
    assert hass.states.get(valve).state == "closed"
    await call(hass, "valve", "open_valve", valve)
    await wait_for(lambda: hass.states.get(valve).state == "open")
    assert simulator.commands[-1] == ("valve", None, "OPEN")


async def test_siren_and_scene(hass: HomeAssistant, simulator) -> None:
    await setup_entry(hass, simulator)
    siren = "siren.simulator_001_siren"
    assert hass.states.get(siren).state == STATE_OFF
    await call(hass, "siren", "turn_on", siren)
    await wait_for(lambda: hass.states.get(siren).state == STATE_ON)

    await call(hass, "scene", "turn_on", "scene.simulator_001_evening")
    assert simulator.commands[-1] == ("evening", None, "ON")


async def test_date_time_datetime(hass: HomeAssistant, simulator) -> None:
    await setup_entry(hass, simulator)
    assert hass.states.get("date.simulator_001_service_date").state == "2026-12-01"
    assert hass.states.get("time.simulator_001_light_on").state == "08:30:00"
    assert hass.states.get("datetime.simulator_001_next_feeding").state == "2026-11-10T18:00:00+00:00"

    await call(hass, "date", "set_value", "date.simulator_001_service_date", date="2027-01-15")
    await wait_for(lambda: hass.states.get("date.simulator_001_service_date").state == "2027-01-15")

    await call(hass, "time", "set_value", "time.simulator_001_light_on", time="07:45:00")
    await wait_for(lambda: hass.states.get("time.simulator_001_light_on").state == "07:45:00")
    assert simulator.commands[-1] == ("light_on", None, "07:45:00")

    when = datetime(2026, 11, 11, 9, 0, tzinfo=UTC)
    await call(hass, "datetime", "set_value", "datetime.simulator_001_next_feeding", datetime=when)
    await wait_for(lambda: hass.states.get("datetime.simulator_001_next_feeding").state == "2026-11-11T09:00:00+00:00")
