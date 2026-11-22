"""Displays (Tegulo): layout, values, taps and the options steps."""

from __future__ import annotations

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service
from wb_smarthome.simulator import Simulator

from custom_components.wb_smarthome.const import CONF_DISPLAY, DOMAIN
from custom_components.wb_smarthome.display_sync import (
    NO_VALUE,
    format_value,
    generate_layout,
    get_display_sync,
)

from .conftest import wait_for

CONFIG = {
    "home": "home",
    "pages": [
        {
            "id": "home", "title": "Office", "grid": {"cols": 4, "rows": 3},
            "widgets": [
                {"id": "clock", "type": "clock", "col": 0, "row": 0, "col_span": 2, "row_span": 2},
                {"id": "desk", "type": "tile", "label": "Desk", "col": 2, "row": 0, "action": "toggle",
                 "entity_id": "light.desk"},
                {"id": "temp", "type": "sensor", "label": "Temperature", "col": 3, "row": 0,
                 "entity_id": "sensor.office_temperature"},
                {"id": "focus", "type": "button", "label": "Focus", "col": 2, "row": 1, "action": "press",
                 "entity_id": "scene.focus"},
                {"id": "lamp", "type": "tile", "label": "Lamp (no action)", "col": 3, "row": 1,
                 "entity_id": "light.lamp"},
            ],
        }
    ],
}


@pytest.fixture
async def display_sim(socket_enabled):
    sim = Simulator(display=True)
    await sim.start("127.0.0.1", 0)
    yield sim
    await sim.stop()


async def setup_display(hass: HomeAssistant, sim: Simulator, config: dict | None = CONFIG) -> MockConfigEntry:
    hass.states.async_set("light.desk", "on", {"friendly_name": "Desk"})
    hass.states.async_set("light.lamp", "off", {"friendly_name": "Lamp"})
    hass.states.async_set("sensor.office_temperature", "21.5", {"unit_of_measurement": "°C"})
    hass.states.async_set("scene.focus", "scening", {"friendly_name": "Focus"})
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=sim.info["id"], title=sim.info["name"],
        data={CONF_HOST: "127.0.0.1", CONF_PORT: sim.port},
        options={CONF_DISPLAY: config} if config else {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def calls(sim: Simulator, method: str) -> list[dict]:
    return [params for name, params in sim.display_calls if name == method]


async def test_layout_and_values(hass: HomeAssistant, display_sim) -> None:
    await setup_display(hass, display_sim)
    await wait_for(lambda: "temp" in display_sim.display_values)

    layout = display_sim.display_layout
    widgets = layout["pages"][0]["widgets"]
    assert [w["id"] for w in widgets] == ["clock", "desk", "temp", "focus", "lamp"]
    assert all("entity_id" not in w for w in widgets), "the device never sees the entities"
    assert display_sim.display_values["temp"] == {"state": "21.5", "unit": "°C"}
    assert display_sim.display_values["desk"]["state"] == "ON"
    assert display_sim.display_values["lamp"]["state"] == "OFF"
    assert "focus" not in display_sim.display_values and "clock" not in display_sim.display_values

    # changes are sent in batches
    hass.states.async_set("sensor.office_temperature", "22.0", {"unit_of_measurement": "°C"})
    hass.states.async_set("light.desk", "off")
    await wait_for(lambda: display_sim.display_values["temp"]["state"] == "22.0"
                   and display_sim.display_values["desk"]["state"] == "OFF")
    batches = calls(display_sim, "Display.SetValues")
    assert {v["widget"] for v in batches[-1]["values"]} == {"desk", "temp"}

    hass.states.async_set("light.desk", "unavailable")
    await wait_for(lambda: display_sim.display_values["desk"]["state"] == NO_VALUE)


async def test_taps_run_only_the_configured_action(hass: HomeAssistant, display_sim) -> None:
    await setup_display(hass, display_sim)
    await wait_for(lambda: display_sim.display_layout is not None)
    # after the setup: it loads the homeassistant and scene integrations with their real services
    toggles = async_mock_service(hass, "homeassistant", "toggle")
    scenes = async_mock_service(hass, "scene", "turn_on")

    await display_sim.tap("desk")
    await wait_for(lambda: len(toggles) == 1)
    assert toggles[0].data == {"entity_id": "light.desk"}

    await display_sim.tap("focus")
    await wait_for(lambda: len(scenes) == 1)
    assert scenes[0].data == {"entity_id": "scene.focus"}

    # not configured: a forged event changes nothing
    await display_sim.fire_event("display_action", "toggle", "lamp")      # tile without action
    await display_sim.fire_event("display_action", "toggle", "focus")     # press widget
    await display_sim.fire_event("display_action", "press", "unknown")
    await display_sim.tap("desk")
    await wait_for(lambda: len(toggles) == 2)
    assert len(toggles) == 2 and len(scenes) == 1


async def test_layout_sent_only_when_it_changed(hass: HomeAssistant, display_sim) -> None:
    entry = await setup_display(hass, display_sim)
    await wait_for(lambda: calls(display_sim, "Display.SetValues"))
    assert len(calls(display_sim, "Display.SetLayout")) == 1

    # reload (e.g. Home Assistant restart): same version on the device, only the values again
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await wait_for(lambda: len(calls(display_sim, "Display.SetValues")) >= 2)
    assert len(calls(display_sim, "Display.SetLayout")) == 1

    # device restarted with another layout (factory reset, other client): sent again
    display_sim.display_layout["version"] = 1
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await wait_for(lambda: len(calls(display_sim, "Display.SetLayout")) == 2)


async def test_options_choose_entities(hass: HomeAssistant, display_sim) -> None:
    entry = await setup_display(hass, display_sim, config=None)
    await wait_for(lambda: get_display_sync(hass, entry.entry_id).info is not None)
    assert display_sim.display_layout is None, "nothing configured: the device keeps its own layout"

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU and result["menu_options"][0] == "display"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "display"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "display_entities"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"title": "Desk", "clock": True, "entities": ["light.desk", "sensor.office_temperature", "scene.focus"]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    config = entry.options[CONF_DISPLAY]
    widgets = {w["id"]: w for w in config["pages"][0]["widgets"]}
    assert widgets["desk"] == {"id": "desk", "label": "Desk", "entity_id": "light.desk", "type": "tile",
                               "action": "toggle", "col": 2, "row": 0}
    assert widgets["office_temperature"]["type"] == "sensor"
    assert widgets["focus"]["type"] == "button" and widgets["focus"]["action"] == "press"
    await wait_for(lambda: display_sim.display_layout is not None
                   and display_sim.display_values.get("office_temperature", {}).get("state") == "21.5")
    assert display_sim.display_layout["pages"][0]["title"] == "Desk"


async def test_options_layout_yaml(hass: HomeAssistant, display_sim) -> None:
    entry = await setup_display(hass, display_sim)
    await wait_for(lambda: get_display_sync(hass, entry.entry_id).info is not None)

    async def submit(layout):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "display"})
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "display_layout"})
        assert result["type"] is FlowResultType.FORM
        return await hass.config_entries.options.async_configure(result["flow_id"], {"layout": layout})

    bad = {"pages": [{"id": "home", "widgets": [{"id": "x", "type": "tile", "col": 4}]}]}
    result = await submit(bad)
    assert result["errors"] == {"base": "invalid_layout"}
    assert "outside the 4x3 grid" in result["description_placeholders"]["error"]

    result = await submit({"pages": [{"id": "home", "widgets": [
        {"id": "s", "type": "button", "action": "toggle", "entity_id": "scene.focus"}]}]})
    assert "use action press" in result["description_placeholders"]["error"]

    good = {"pages": [{"id": "home", "title": "Mini", "grid": {"cols": 2, "rows": 1}, "widgets": [
        {"id": "t", "type": "sensor", "col": 1, "entity_id": "sensor.office_temperature"}]}]}
    result = await submit(good)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    await wait_for(lambda: display_sim.display_layout["pages"][0]["title"] == "Mini"
                   and display_sim.display_values.get("t", {}).get("state") == "21.5")


async def test_device_without_display(hass: HomeAssistant, simulator) -> None:
    entry = await setup_display(hass, simulator)
    await wait_for(lambda: "Display.GetInfo" in simulator.wake_requests)
    assert "Display.SetLayout" not in simulator.wake_requests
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
    assert first["id"] == "home" and second["id"] == "page_2" and second["title"] == "Home 2"
    ids = [w["id"] for page in layout["pages"] for w in page["widgets"]]
    assert len(ids) == len(set(ids)) and all(len(i) <= 23 for i in ids)
    assert generate_layout(hass, [], "Empty", clock=False)["pages"][0]["widgets"] == []
