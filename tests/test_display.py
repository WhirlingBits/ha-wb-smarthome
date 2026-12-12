"""Displays (Tegulo): the layout lives on the device; Home Assistant reads it, sends values and runs taps."""

from __future__ import annotations

import asyncio
import copy

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, SupportsResponse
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
    normalize_layout,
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


async def test_values_only_on_request(hass: HomeAssistant, display_sim) -> None:
    """The device decides: all values when it asks for them, changes only of the shown page."""
    await setup_display(hass, display_sim)
    await wait_for(lambda: calls(display_sim, "Display.SetValues"))
    await hass.async_block_till_done()
    count = len(calls(display_sim, "Display.SetValues"))

    # another page is shown: values for its widgets, changes of the home page are no longer sent
    # (changed by openHAB meanwhile: the request carries a new layout version, Home Assistant reads it again)
    layout = copy.deepcopy(LAYOUT)
    layout["pages"].append({"id": "detail", "grid": {"cols": 2, "rows": 1}, "widgets": [
        {"id": "temp2", "type": "sensor", "source": {"homeassistant": "sensor.office_temperature"}}]})
    display_sim.display_layout = device_layout(layout)
    await display_sim.show_page("detail")
    await wait_for(lambda: len(calls(display_sim, "Display.SetValues")) > count
                   and [v["widget"] for v in calls(display_sim, "Display.SetValues")[-1]["values"]] == ["temp2"])
    assert len(calls(display_sim, "Display.GetLayout")) == 2
    # reading the layout makes the device ask for everything once more ("connect"): let it be answered
    await wait_for(lambda: display_sim.display_requests[-1]["reason"] == "connect")
    await asyncio.sleep(0.2)
    await hass.async_block_till_done()
    hass.states.async_set("light.desk", "off")
    hass.states.async_set("sensor.office_temperature", "23.0", {"unit_of_measurement": "°C"})
    await wait_for(lambda: display_sim.display_values.get("temp2", {}).get("state") == "23.0")
    await asyncio.sleep(0.5)
    await hass.async_block_till_done()
    assert display_sim.display_values["desk"]["state"] == "ON", "not shown: not sent"
    assert {v["widget"] for v in calls(display_sim, "Display.SetValues")[-1]["values"]} == {"temp2"}

    # the regular request of the device: all values again
    await display_sim.request("refresh")
    await wait_for(lambda: display_sim.display_values["desk"]["state"] == "OFF")
    assert {v["widget"] for v in calls(display_sim, "Display.SetValues")[-1]["values"]} == {
        "desk", "temp", "lamp", "temp2"}


# A display with the predefined widgets: one entity per widget, or one per field
WIDGETS_LAYOUT = {
    "pages": [{"id": "home", "grid": {"cols": 4, "rows": 3}, "widgets": [
        {"id": "ceiling", "type": "light", "source": {"homeassistant": "light.ceiling"}},
        {"id": "heating", "type": "thermostat", "col": 1, "source": {"homeassistant": "climate.living"}},
        {"id": "blind", "type": "cover", "col": 2, "source": {"homeassistant": "cover.living"}},
        {"id": "music", "type": "media", "col": 3, "source": {"homeassistant": "media_player.living"}},
        {"id": "room", "type": "climate", "row": 1,
         "source": {"homeassistant": {"temperature": "sensor.living_t", "humidity": "sensor.living_h"}}},
        {"id": "pv", "type": "energy", "col": 1, "row": 1,
         "source": {"homeassistant": {"power": "sensor.pv_power", "today": "sensor.pv_today"}}},
        {"id": "car", "type": "car", "col": 2, "row": 1, "source": {"homeassistant": {
            "battery": "sensor.car_battery", "range": "sensor.car_range", "charging": "binary_sensor.car_charging",
            "location": "device_tracker.car"}}},
        {"id": "weather", "type": "weather", "col": 3, "row": 1, "source": {"homeassistant": "weather.home"}},
        {"id": "boiler", "type": "thermostat", "row": 2,
         "source": {"homeassistant": {"current": "sensor.boiler_t", "target": "input_number.boiler_set"}}},
    ]}],
}


async def test_predefined_widgets(hass: HomeAssistant, display_sim) -> None:
    display_sim.display_layout = device_layout(copy.deepcopy(WIDGETS_LAYOUT))
    hass.config.language = "de"
    hass.states.async_set("light.ceiling", "on", {"brightness": 128, "supported_color_modes": ["hs"],
                                                  "rgb_color": [255, 149, 0]})
    hass.states.async_set("climate.living", "heat", {"current_temperature": 20.5, "temperature": 21,
                                                     "hvac_action": "heating", "hvac_modes": ["off", "heat", "auto"],
                                                     "min_temp": 7, "max_temp": 30, "target_temp_step": 0.5,
                                                     "icon": "mdi:radiator"})
    hass.states.async_set("cover.living", "open", {"current_position": 60})
    hass.states.async_set("media_player.living", "playing", {"media_title": "Clair de Lune",
                                                             "media_artist": "Debussy", "volume_level": 0.35})
    hass.states.async_set("sensor.living_t", "21.8", {"unit_of_measurement": "°C"})
    hass.states.async_set("sensor.living_h", "46", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.pv_power", "3400", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.pv_today", "12.3", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.car_battery", "78", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.car_range", "412", {"unit_of_measurement": "km"})
    hass.states.async_set("binary_sensor.car_charging", "on")
    hass.states.async_set("device_tracker.car", "home")
    hass.states.async_set("weather.home", "rainy", {"temperature": 8.5, "humidity": 71, "wind_speed": 14,
                                                    "wind_speed_unit": "km/h"})
    hass.states.async_set("sensor.boiler_t", "48")
    hass.states.async_set("input_number.boiler_set", "55", {"min": 40, "max": 70, "step": 1})
    forecasts = async_mock_service(hass, "weather", "get_forecasts", supports_response=SupportsResponse.ONLY,
                                   response={"weather.home": {"forecast": [
                                       {"datetime": "2026-11-23T11:00:00+00:00", "condition": "sunny",
                                        "temperature": 9.6, "templow": 2.2}]}})
    entry = await setup_display(hass, display_sim)
    await wait_for(lambda: "boiler" in display_sim.display_values)
    values = display_sim.display_values

    assert values["ceiling"] == {"state": "on", "attrs": {"brightness": 50, "color": "#ff9500"}}
    assert values["heating"] == {"state": "20.5", "unit": "°C", "icon": "mdi:radiator", "attrs": {
        "target": 21, "mode": "heat", "action": "heating", "min": 7, "max": 30, "step": 0.5, "modes": "off,heat,auto"}}
    assert values["blind"] == {"state": "open", "attrs": {"position": 60}}
    assert values["music"] == {"state": "playing", "attrs": {"title": "Clair de Lune", "artist": "Debussy",
                                                             "volume": 35}}
    assert values["room"] == {"state": "21.8", "unit": "°C", "attrs": {"humidity": 46}}
    assert values["pv"] == {"state": "3400", "unit": "W", "attrs": {"today": "12.3 kWh"}}
    assert values["car"] == {"state": "78", "unit": "%",
                             "attrs": {"range": "412 km", "charging": True, "location": "Zuhause"}}
    assert values["weather"] == {"state": "rainy", "unit": "°C", "attrs": {
        "temperature": 8.5, "humidity": 71, "wind": "14 km/h", "day1": "Mo|sunny|10|2"}}
    assert values["boiler"] == {"state": "48", "unit": "°C",  # unit of Home Assistant, limits of the number
                                "attrs": {"target": 55, "min": 40, "max": 70, "step": 1}}
    assert len(forecasts) == 1

    # a change of one field entity: only that widget, the forecast from the cache
    hass.states.async_set("sensor.living_h", "50", {"unit_of_measurement": "%"})
    await wait_for(lambda: values["room"]["attrs"]["humidity"] == 50)
    await display_sim.request("refresh")
    await wait_for(lambda: len(calls(display_sim, "Display.SetValues")) >= 3)
    assert len(forecasts) == 1
    hass.states.async_set("light.ceiling", "off", {"supported_color_modes": ["hs"]})
    await wait_for(lambda: values["ceiling"] == {"state": "off", "attrs": {"color": "#ffffff"}})

    # controls run the service that fits the widget
    turn_on = async_mock_service(hass, "light", "turn_on")
    toggle = async_mock_service(hass, "homeassistant", "toggle")
    set_temperature = async_mock_service(hass, "climate", "set_temperature")
    set_value = async_mock_service(hass, "input_number", "set_value")
    close = async_mock_service(hass, "cover", "close_cover")
    play_pause = async_mock_service(hass, "media_player", "media_play_pause")
    await display_sim.tap("ceiling")
    await display_sim.control("ceiling", "set", 30)
    await display_sim.control("heating", "set", 21.5)
    await display_sim.control("boiler", "set", 56)
    await display_sim.control("blind", "down")
    await display_sim.control("music", "play_pause")
    hvac_mode = async_mock_service(hass, "climate", "set_hvac_mode")
    position = async_mock_service(hass, "cover", "set_cover_position")
    volume = async_mock_service(hass, "media_player", "volume_set")
    await display_sim.control("heating", "mode", option="auto")
    await display_sim.control("ceiling", "color", option="#ff3b30")
    await display_sim.control("blind", "set", 25)
    await display_sim.control("music", "set", 80)
    await wait_for(lambda: play_pause and close and set_value and set_temperature and len(turn_on) == 2 and toggle
                   and hvac_mode and position and volume)
    assert hvac_mode[0].data == {"entity_id": "climate.living", "hvac_mode": "auto"}
    assert turn_on[1].data == {"entity_id": "light.ceiling", "rgb_color": [255, 59, 48]}
    assert position[0].data == {"entity_id": "cover.living", "position": 25}
    assert volume[0].data == {"entity_id": "media_player.living", "volume_level": 0.8}
    assert toggle[0].data == {"entity_id": "light.ceiling"}
    assert turn_on[0].data == {"entity_id": "light.ceiling", "brightness_pct": 30}
    assert set_temperature[0].data == {"entity_id": "climate.living", "temperature": 21.5}
    assert set_value[0].data == {"entity_id": "input_number.boiler_set", "value": 56}
    assert close[0].data == {"entity_id": "cover.living"}
    assert play_pause[0].data == {"entity_id": "media_player.living"}

    # controls a widget does not have are ignored
    stop = async_mock_service(hass, "cover", "stop_cover")
    await display_sim.control("music", "stop")
    await display_sim.control("room", "set", 3)
    await display_sim.control("blind", "stop")
    await wait_for(lambda: stop)
    assert len(stop) == 1 and len(turn_on) == 2 and len(set_temperature) == 1
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_generated_predefined_widgets(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.pv", "100", {"device_class": "power", "unit_of_measurement": "W"})
    layout = generate_layout(hass, ["light.a", "climate.b", "cover.c", "weather.d", "media_player.e",
                                    "sensor.pv", "input_boolean.f", "scene.g"], "Home", clock=False)
    types = [w["type"] for w in layout["pages"][0]["widgets"]]
    assert types == ["light", "thermostat", "cover", "weather", "media", "energy", "switch", "button"]
    assert all("action" not in w for w in layout["pages"][0]["widgets"][:7])
    assert layout["pages"][0]["widgets"][7]["icon"] == "mdi:palette", "buttons get their icon in the layout"


async def test_layout_editor_websocket(hass: HomeAssistant, hass_ws_client, display_sim) -> None:
    """The layout editor of the overview page: read the layout of the device, store an edited one."""
    entry = await setup_display(hass, display_sim)
    await wait_for(lambda: get_display_sync(hass, entry.entry_id).layout is not None)
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": "wb_smarthome/devices"})
    assert (await client.receive_json())["result"]["devices"][0]["display"] is True

    await client.send_json_auto_id({"type": "wb_smarthome/display_get", "entry_id": entry.entry_id})
    result = (await client.receive_json())["result"]
    assert "version" not in result["layout"]
    assert widgets(result["layout"])["desk"]["source"]["openhab"] == "Desk_Light"
    assert result["widgets"]["thermostat"]["fields"][:2] == ["current", "target"]
    assert result["info"]["max_grid"] == 8 and result["actions"] == ["toggle", "press", "page"]

    edited = copy.deepcopy(result["layout"])
    page = edited["pages"][0]
    page["widgets"] = [w for w in page["widgets"] if w["id"] != "oh_only"]
    page["widgets"].append({"id": "room", "type": "climate", "col": 0, "row": 2, "icon": "mdi:sofa",
                            "source": {"homeassistant": {"temperature": "sensor.office_temperature"}}})
    desk = next(w for w in page["widgets"] if w["id"] == "desk")
    desk["source"] = {"homeassistant": "light.lamp"}  # the editor only sends its own source
    await client.send_json_auto_id({"type": "wb_smarthome/display_save", "entry_id": entry.entry_id, "layout": edited})
    response = await client.receive_json()
    assert response["success"], response
    stored = widgets(display_sim.display_layout)
    assert stored["room"]["icon"] == "mdi:sofa"
    assert stored["desk"]["source"] == {"openhab": "Desk_Light", "homeassistant": "light.lamp"}, "openHAB kept"
    await wait_for(lambda: display_sim.display_values.get("room", {}).get("state") == "21.5")

    bad = copy.deepcopy(edited)
    bad["pages"][0]["widgets"][0]["col"] = 9
    await client.send_json_auto_id({"type": "wb_smarthome/display_save", "entry_id": entry.entry_id, "layout": bad})
    response = await client.receive_json()
    assert response["error"]["code"] == "invalid_layout" and "col" in response["error"]["message"]

    await client.send_json_auto_id({"type": "wb_smarthome/display_get", "entry_id": "nope"})
    assert (await client.receive_json())["error"]["code"] == "not_display"


async def test_layout_editor_does_not_overwrite_other_changes(hass: HomeAssistant, hass_ws_client, display_sim) -> None:
    """openHAB changed the layout while the editor was open: saving is refused, nothing is lost."""
    entry = await setup_display(hass, display_sim)
    await wait_for(lambda: get_display_sync(hass, entry.entry_id).layout is not None)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "wb_smarthome/display_get", "entry_id": entry.entry_id})
    loaded = (await client.receive_json())["result"]
    assert loaded["version"] == display_sim.display_layout["version"]

    other = copy.deepcopy(display_sim.display_layout)  # openHAB adds a page
    other["pages"].append({"id": "oh_page", "title": "openHAB", "widgets": []})
    display_sim.display_layout = device_layout(other)

    edited = copy.deepcopy(loaded["layout"])
    edited["pages"][0]["title"] = "Edited"
    await client.send_json_auto_id({"type": "wb_smarthome/display_save", "entry_id": entry.entry_id,
                                    "layout": edited, "version": loaded["version"]})
    response = await client.receive_json()
    assert response["error"]["code"] == "layout_changed"
    assert [p["id"] for p in display_sim.display_layout["pages"]][-1] == "oh_page", "the change of openHAB is kept"

    # loaded again: saving works and starts from the layout with the page of openHAB
    await client.send_json_auto_id({"type": "wb_smarthome/display_get", "entry_id": entry.entry_id})
    loaded = (await client.receive_json())["result"]
    assert loaded["layout"]["pages"][-1]["id"] == "oh_page"
    edited = copy.deepcopy(loaded["layout"])
    edited["pages"][0]["title"] = "Edited"
    await client.send_json_auto_id({"type": "wb_smarthome/display_save", "entry_id": entry.entry_id,
                                    "layout": edited, "version": loaded["version"]})
    response = await client.receive_json()
    assert response["success"], response
    assert response["result"]["version"] == display_sim.display_layout["version"]
    assert display_sim.display_layout["pages"][0]["title"] == "Edited"


def test_texts_cut_to_the_bytes_of_the_device() -> None:
    layout = normalize_layout({"pages": [{"id": "p", "title": "Ä" * 30, "widgets": [
        {"id": "w", "type": "text", "label": "ü" * 25, "text": "€" * 30}]}]})
    page = layout["pages"][0]
    widget = page["widgets"][0]
    assert page["title"] == "Ä" * 19 and len(page["title"].encode()) == 38
    assert widget["label"] == "ü" * 19
    assert widget["text"] == "€" * 21 and len(widget["text"].encode()) == 63
    assert normalize_layout({"pages": [{"id": "p", "title": "Küche"}]})["pages"][0]["title"] == "Küche"
