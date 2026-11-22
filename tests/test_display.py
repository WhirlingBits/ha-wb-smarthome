"""Displays (Tegulo): the layout lives on the device; Home Assistant reads it, sends values and runs taps."""

from __future__ import annotations

import copy
from datetime import timedelta

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service
from wb_smarthome.display import device_layout
from wb_smarthome.simulator import Simulator

from custom_components.wb_smarthome.const import CONF_DISPLAY, DOMAIN
from custom_components.wb_smarthome.display_sync import (
    NO_VALUE,
    format_value,
    generate_layout,
    get_display_sync,
)

from .conftest import wait_for

# The layout as the device stores it: sources of Home Assistant and openHAB side by side
LAYOUT = {
    "home": "home",
    "pages": [
        {
            "id": "home", "title": "Office", "grid": {"cols": 4, "rows": 3},
            "widgets": [
                {"id": "clock", "type": "clock", "col": 0, "row": 0, "col_span": 2, "row_span": 2},
                {"id": "desk", "type": "tile", "label": "Desk", "col": 2, "row": 0, "action": "toggle",
                 "source": {"homeassistant": "light.desk", "openhab": "Desk_Light"}},
                {"id": "temp", "type": "sensor", "label": "Temperature", "col": 3, "row": 0,
                 "source": {"homeassistant": "sensor.office_temperature"}},
                {"id": "focus", "type": "button", "label": "Focus", "col": 2, "row": 1, "action": "press",
                 "source": {"homeassistant": "scene.focus"}},
                {"id": "lamp", "type": "tile", "label": "Lamp (no action)", "col": 3, "row": 1,
                 "source": {"homeassistant": "light.lamp"}},
                {"id": "oh_only", "type": "tile", "label": "openHAB only", "col": 0, "row": 2, "action": "toggle",
                 "source": {"openhab": "Garage_Door"}},
            ],
        }
    ],
}


@pytest.fixture
async def display_sim(socket_enabled):
    sim = Simulator(display=True)
    sim.display_layout = device_layout(copy.deepcopy(LAYOUT))  # configured before: stored on the device
    await sim.start("127.0.0.1", 0)
    yield sim
    await sim.stop()


async def setup_display(hass: HomeAssistant, sim: Simulator, options: dict | None = None) -> MockConfigEntry:
    hass.states.async_set("light.desk", "on", {"friendly_name": "Desk"})
    hass.states.async_set("light.lamp", "off", {"friendly_name": "Lamp"})
    hass.states.async_set("sensor.office_temperature", "21.5", {"unit_of_measurement": "°C"})
    hass.states.async_set("scene.focus", "scening", {"friendly_name": "Focus"})
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=sim.info["id"], title=sim.info["name"],
        data={CONF_HOST: "127.0.0.1", CONF_PORT: sim.port}, options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def calls(sim: Simulator, method: str) -> list[dict]:
    return [params for name, params in sim.display_calls if name == method]


def widgets(layout: dict) -> dict[str, dict]:
    return {w["id"]: w for page in layout["pages"] for w in page["widgets"]}


async def test_reads_the_layout_and_sends_only_values(hass: HomeAssistant, display_sim) -> None:
    await setup_display(hass, display_sim)
    await wait_for(lambda: "temp" in display_sim.display_values)

    assert len(calls(display_sim, "Display.GetLayout")) == 1
    assert calls(display_sim, "Display.SetLayout") == [], "the configuration on the device is not touched"
    assert display_sim.display_values["temp"] == {"state": "21.5", "unit": "°C"}
    assert display_sim.display_values["desk"]["state"] == "ON"
    assert display_sim.display_values["lamp"]["state"] == "OFF"
    assert "oh_only" not in display_sim.display_values, "openHAB sources are not Home Assistant's business"
    assert "focus" not in display_sim.display_values and "clock" not in display_sim.display_values

    # changes are sent in batches
    hass.states.async_set("sensor.office_temperature", "22.0", {"unit_of_measurement": "°C"})
    hass.states.async_set("light.desk", "off")
    await wait_for(lambda: display_sim.display_values["temp"]["state"] == "22.0"
                   and display_sim.display_values["desk"]["state"] == "OFF")
    assert {v["widget"] for v in calls(display_sim, "Display.SetValues")[-1]["values"]} == {"desk", "temp"}

    hass.states.async_set("light.desk", "unavailable")
    await wait_for(lambda: display_sim.display_values["desk"]["state"] == NO_VALUE)


async def test_reconnect_reads_again_and_never_writes(hass: HomeAssistant, display_sim) -> None:
    entry = await setup_display(hass, display_sim)
    await wait_for(lambda: calls(display_sim, "Display.SetValues"))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await wait_for(lambda: len(calls(display_sim, "Display.SetValues")) >= 2)
    assert len(calls(display_sim, "Display.GetLayout")) == 2
    assert calls(display_sim, "Display.SetLayout") == []

    # changed on the device (e.g. by openHAB): the next connect follows it
    display_sim.display_layout["pages"][0]["widgets"][2]["source"] = {"homeassistant": "light.lamp"}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await wait_for(lambda: display_sim.display_values.get("temp", {}).get("state") == "OFF")


async def test_taps_run_only_the_configured_action(hass: HomeAssistant, display_sim) -> None:
    entry = await setup_display(hass, display_sim)
    await wait_for(lambda: get_display_sync(hass, entry.entry_id).layout is not None)
    # after the setup: it loads the homeassistant and scene integrations with their real services
    toggles = async_mock_service(hass, "homeassistant", "toggle")
    scenes = async_mock_service(hass, "scene", "turn_on")

    await display_sim.tap("desk")
    await wait_for(lambda: len(toggles) == 1)
    assert toggles[0].data == {"entity_id": "light.desk"}

    await display_sim.tap("focus")
    await wait_for(lambda: len(scenes) == 1)
    assert scenes[0].data == {"entity_id": "scene.focus"}

    # not configured for Home Assistant: nothing happens
    await display_sim.tap("oh_only")                                       # openHAB source only
    await display_sim.fire_event("display_action", "toggle", "lamp")      # tile without action
    await display_sim.fire_event("display_action", "toggle", "focus")     # press widget
    await display_sim.fire_event("display_action", "press", "unknown")
    await display_sim.tap("desk")
    await wait_for(lambda: len(toggles) == 2)
    assert len(toggles) == 2 and len(scenes) == 1


async def test_layout_of_earlier_versions_moves_to_the_device(hass: HomeAssistant, display_sim) -> None:
    old = {"pages": [{"id": "home", "title": "Old", "widgets": [
        {"id": "desk", "type": "tile", "col": 0, "action": "toggle", "entity_id": "light.desk"}]}]}
    entry = await setup_display(hass, display_sim, options={CONF_DISPLAY: old})
    await wait_for(lambda: calls(display_sim, "Display.SetLayout"))
    await hass.async_block_till_done()

    assert CONF_DISPLAY not in entry.options, "the options no longer hold the layout"
    stored = widgets(display_sim.display_layout)
    assert display_sim.display_layout["pages"][0]["title"] == "Old"
    assert stored["desk"]["source"] == {"openhab": "Desk_Light", "homeassistant": "light.desk"}
    assert len(calls(display_sim, "Display.SetLayout")) == 1


async def test_options_choose_entities(hass: HomeAssistant, display_sim) -> None:
    entry = await setup_display(hass, display_sim)
    await wait_for(lambda: get_display_sync(hass, entry.entry_id).layout is not None)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU and result["menu_options"][0] == "display"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "display"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "display_entities"})
    assert result["type"] is FlowResultType.FORM
    assert result["data_schema"]({})["clock"] is True
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"title": "Desk", "clock": True, "entities": ["light.desk", "sensor.office_temperature", "scene.focus"]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    assert CONF_DISPLAY not in entry.options, "stored on the device, not in Home Assistant"
    stored = widgets(display_sim.display_layout)
    assert display_sim.display_layout["pages"][0]["title"] == "Desk"
    assert stored["desk"]["source"] == {"openhab": "Desk_Light", "homeassistant": "light.desk"}, \
        "the openHAB source of the same widget is kept"
    assert stored["office_temperature"]["type"] == "sensor"
    assert stored["focus"]["type"] == "button" and stored["focus"]["action"] == "press"
    await wait_for(lambda: display_sim.display_values.get("office_temperature", {}).get("state") == "21.5")


async def test_options_layout_yaml(hass: HomeAssistant, display_sim) -> None:
    entry = await setup_display(hass, display_sim)
    await wait_for(lambda: get_display_sync(hass, entry.entry_id).layout is not None)

    async def submit(layout):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "display"})
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "display_layout"})
        assert result["type"] is FlowResultType.FORM
        shown = result["data_schema"].schema
        suggested = next(iter(shown)).description["suggested_value"]
        assert widgets(suggested)["desk"]["source"]["openhab"] == "Desk_Light", "shows what the device stores"
        return await hass.config_entries.options.async_configure(result["flow_id"], {"layout": layout})

    bad = {"pages": [{"id": "home", "widgets": [{"id": "x", "type": "tile", "col": 4}]}]}
    result = await submit(bad)
    assert result["errors"] == {"base": "invalid_layout"}
    assert "outside the 4x3 grid" in result["description_placeholders"]["error"]

    result = await submit({"pages": [{"id": "home", "widgets": [
        {"id": "s", "type": "button", "action": "toggle", "entity_id": "scene.focus"}]}]})
    assert "use action press" in result["description_placeholders"]["error"]

    good = {"pages": [{"id": "home", "title": "Mini", "grid": {"cols": 2, "rows": 1}, "widgets": [
        {"id": "temp", "type": "sensor", "col": 1, "entity_id": "sensor.office_temperature"}]}]}
    result = await submit(good)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert widgets(display_sim.display_layout)["temp"]["source"] == {"homeassistant": "sensor.office_temperature"}
    await wait_for(lambda: display_sim.display_values.get("temp", {}).get("state") == "21.5")


async def test_device_without_display(hass: HomeAssistant, simulator) -> None:
    entry = await setup_display(hass, simulator)
    await wait_for(lambda: "Display.GetInfo" in simulator.wake_requests)
    assert "Display.GetLayout" not in simulator.wake_requests
    assert get_display_sync(hass, entry.entry_id).info is None
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "display" not in result["menu_options"]


async def test_format_value(hass: HomeAssistant) -> None:
    hass.states.async_set("climate.office", "heat", {"current_temperature": 20.5})
    hass.states.async_set("sensor.missing", "unknown")
    hass.states.async_set("cover.blind", "open")
    hass.states.async_set("sensor.long", "x" * 100)
    assert format_value(hass, hass.states.get("climate.office")) == {"state": "20.5", "unit": "°C"}
    assert format_value(hass, hass.states.get("sensor.missing"))["state"] == NO_VALUE
    assert format_value(hass, None)["state"] == NO_VALUE
    assert format_value(hass, hass.states.get("cover.blind"))["state"] == "open"
    assert len(format_value(hass, hass.states.get("sensor.long"))["state"].encode()) <= 63


async def test_generate_layout(hass: HomeAssistant) -> None:
    entities = [f"light.lamp_{i}" for i in range(10)] + ["sensor.a_very_long_entity_object_id_for_testing"] * 2
    layout = generate_layout(hass, entities, "Home", clock=True)
    first, second = layout["pages"]
    assert len(first["widgets"]) == 1 + 8 and len(second["widgets"]) == 4
    assert first["widgets"][1]["source"] == {"homeassistant": "light.lamp_0"}
    assert first["id"] == "home" and second["id"] == "page_2" and second["title"] == "Home 2"
    ids = [w["id"] for page in layout["pages"] for w in page["widgets"]]
    assert len(ids) == len(set(ids)) and all(len(i) <= 23 for i in ids)
    assert generate_layout(hass, [], "Empty", clock=False)["pages"][0]["widgets"] == []


async def test_values_are_sent_regularly(hass: HomeAssistant, display_sim) -> None:
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry = await setup_display(hass, display_sim)
    await wait_for(lambda: calls(display_sim, "Display.SetValues"))
    count = len(calls(display_sim, "Display.SetValues"))

    # nothing changed, a minute later: all values again (the device greys out what is not renewed)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await wait_for(lambda: len(calls(display_sim, "Display.SetValues")) == count + 1)
    sent = {v["widget"] for v in calls(display_sim, "Display.SetValues")[-1]["values"]}
    assert sent == {"desk", "temp", "lamp"}

    # stops with the entry
    assert await hass.config_entries.async_unload(entry.entry_id)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=200))
    await hass.async_block_till_done()
    assert len(calls(display_sim, "Display.SetValues")) == count + 1
