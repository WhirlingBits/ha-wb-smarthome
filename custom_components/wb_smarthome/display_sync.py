"""Displays (Tegulo): layout, values and controls between Home Assistant and the device.

The device stores the layout, including the data source of every widget per
smart home system: one entity for the whole widget (``"source":
{"homeassistant": "climate.office"}``, its state and attributes fill the fields
of the widget type) or one entity per field (``{"homeassistant":
{"temperature": "sensor.t", "humidity": "sensor.h"}}``). Home Assistant reads
the layout on every connect (Display.GetLayout). The device asks for values
(notification Display.Request): Home Assistant answers with the values of its
own sources and sends the changes of the requested ``watch`` widgets until the
next request. Taps and controls arrive as Display.Action and run the service
that fits the widget; nothing else can be triggered from the device. The
layout is written only when it is edited on the configuration page, keeping
the sources of other systems (openHAB) on the same display.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, ATTR_UNIT_OF_MEASUREMENT, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import dt as dt_util, slugify

from .const import CONF_DISPLAY
from .lib.wb_smarthome import RpcError, WbSmarthomeDevice, WbSmarthomeError
from .lib.wb_smarthome.display import (
    MAX_ID_LEN,
    MAX_PAGES,
    NOTIFY_DISPLAY_ACTION,
    NOTIFY_DISPLAY_REQUEST,
    SOURCE_HOMEASSISTANT,
    WIDGETS,
    DisplayRequest,
    LayoutError,
    clip_state,
    device_layout,
    forecast_day,
    iter_widgets,
    merge_sources,
    parse_request,
    source_refs,
    validate_layout,
    value_entry,
    widget_fields,
)

_LOGGER = logging.getLogger(__name__)

DATA_DISPLAY = "wb_smarthome_display"
DEBOUNCE_SECONDS = 0.3
NO_VALUE = "–"

#: Entities whose tile toggles on a tap (homeassistant.toggle)
TOGGLE_DOMAINS = {"light", "switch", "fan", "input_boolean", "cover", "siren", "humidifier", "valve", "media_player",
                  "automation", "climate"}
#: Entities shown with a large value
SENSOR_DOMAINS = {"sensor", "number", "input_number", "counter", "weather", "climate"}
#: Entities started by a button (action "press") and the service for it
PRESS_SERVICES = {
    "scene": ("scene", "turn_on"),
    "script": ("script", "turn_on"),
    "button": ("button", "press"),
    "input_button": ("input_button", "press"),
    "automation": ("automation", "trigger"),
}

GRID_COLS, GRID_ROWS = 4, 3
LABEL_LEN = 39
#: Daily forecasts of weather entities are asked for at most this often (weather.get_forecasts)
FORECAST_CACHE_SECONDS = 1800
WEEKDAYS = {"de": ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"), "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")}

#: Predefined widgets for an entity of a domain (generated layouts)
DOMAIN_WIDGETS = {
    "light": "light", "switch": "switch", "input_boolean": "switch", "fan": "switch", "siren": "switch",
    "climate": "thermostat", "water_heater": "thermostat", "cover": "cover", "weather": "weather",
    "media_player": "media",
}
#: Fields of predefined widgets that are numbers (controls and bars need them)
NUMBER_FIELDS = {"brightness", "current", "target", "temperature", "humidity", "co2", "position", "volume",
                 "battery", "power"}
#: Fields that are on/off
BOOL_FIELDS = {"charging", "plugged"}
#: Light colour modes with a colour (else only brightness or white)
COLOR_MODES = {"hs", "rgb", "rgbw", "rgbww", "xy"}
#: Icons when an entity has none of its own (the device shows the icons of its font, mdi:...)
DEVICE_CLASS_ICONS = {
    "temperature": "mdi:thermometer", "humidity": "mdi:water-percent", "power": "mdi:flash",
    "energy": "mdi:lightning-bolt", "carbon_dioxide": "mdi:molecule-co2", "battery": "mdi:battery",
    "motion": "mdi:motion-sensor", "occupancy": "mdi:motion-sensor", "door": "mdi:door", "window": "mdi:window-open",
    "garage_door": "mdi:garage", "garage": "mdi:garage", "moisture": "mdi:water", "smoke": "mdi:smoke-detector",
    "illuminance": "mdi:weather-sunny", "pressure": "mdi:gauge", "opening": "mdi:door-open", "lock": "mdi:lock",
    "plug": "mdi:power-plug", "outlet": "mdi:power-socket-de", "gas": "mdi:gas-cylinder", "shutter": "mdi:window-shutter",
    "blind": "mdi:blinds", "curtain": "mdi:curtains", "gate": "mdi:gate", "tv": "mdi:television", "speaker": "mdi:speaker",
}
DOMAIN_ICONS = {
    "light": "mdi:lightbulb", "switch": "mdi:toggle-switch", "input_boolean": "mdi:toggle-switch", "fan": "mdi:fan",
    "scene": "mdi:palette", "script": "mdi:script-text", "automation": "mdi:robot", "button": "mdi:gesture-tap-button",
    "input_button": "mdi:gesture-tap-button", "lock": "mdi:lock", "vacuum": "mdi:robot-vacuum",
    "person": "mdi:account", "device_tracker": "mdi:account", "sun": "mdi:weather-sunny", "camera": "mdi:cctv",
    "alarm_control_panel": "mdi:shield-home", "water_heater": "mdi:water-boiler", "cover": "mdi:window-shutter",
    "climate": "mdi:thermostat", "media_player": "mdi:speaker", "weather": "mdi:weather-partly-cloudy",
    "calendar": "mdi:calendar", "timer": "mdi:timer-outline", "counter": "mdi:counter",
}


def entity_icon(hass: HomeAssistant, state: State | None, fallback: bool = True) -> str | None:
    """mdi icon of an entity: its own (attribute or registry), else one for its device class or domain."""
    if state is None:
        return None
    icon = state.attributes.get("icon")
    if not icon:
        entry = er.async_get(hass).async_get(state.entity_id)
        icon = entry.icon if entry else None
    if not icon and fallback:
        icon = DEVICE_CLASS_ICONS.get(state.attributes.get("device_class") or "") or DOMAIN_ICONS.get(state.domain)
    return icon if isinstance(icon, str) and icon.startswith("mdi:") else None


def _hex(rgb: Any) -> str | None:
    if isinstance(rgb, (list, tuple)) and len(rgb) == 3:
        return "#%02x%02x%02x" % tuple(max(0, min(255, int(c))) for c in rgb)
    return None


def _rgb(hex_color: Any) -> list[int] | None:
    if isinstance(hex_color, str) and len(hex_color) == 7 and hex_color[0] == "#":
        try:
            return [int(hex_color[i:i + 2], 16) for i in (1, 3, 5)]
        except ValueError:
            return None
    return None


def get_display_sync(hass: HomeAssistant, entry_id: str) -> DisplaySync | None:
    return hass.data.get(DATA_DISPLAY, {}).get(entry_id)


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------
def _precision(hass: HomeAssistant, entity_id: str) -> int | None:
    entry = er.async_get(hass).async_get(entity_id)
    if entry is None:
        return None
    sensor = entry.options.get("sensor", {})
    precision = sensor.get("display_precision", sensor.get("suggested_display_precision"))
    return precision if isinstance(precision, int) else None


def format_value(hass: HomeAssistant, state: State | None) -> dict[str, str]:
    """The value of a widget for an entity state: {"state": text, "unit": text}."""
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return {"state": NO_VALUE, "unit": ""}
    domain = state.domain
    attrs = state.attributes
    unit = attrs.get(ATTR_UNIT_OF_MEASUREMENT) or ""
    text = state.state
    if domain == "climate" and attrs.get("current_temperature") is not None:
        text, unit = str(attrs["current_temperature"]), hass.config.units.temperature_unit
    elif domain == "weather" and attrs.get("temperature") is not None:
        text, unit = str(attrs["temperature"]), attrs.get("temperature_unit") or hass.config.units.temperature_unit
    elif text in ("on", "off"):
        text = text.upper()  # tiles are highlighted for ON
    else:
        precision = _precision(hass, state.entity_id)
        if precision is not None:
            try:
                text = f"{float(text):.{precision}f}"
            except ValueError:
                pass
    return {"state": clip_state(text), "unit": clip_state(unit)[:11]}


# ---------------------------------------------------------------------------
# Generated layouts (options flow, "pick entities")
# ---------------------------------------------------------------------------
def _widget_for(hass: HomeAssistant, entity_id: str, widget_id: str) -> dict[str, Any]:
    domain = entity_id.split(".", 1)[0]
    state = hass.states.get(entity_id)
    label = (state.name if state else entity_id.split(".", 1)[1])[:LABEL_LEN]
    widget: dict[str, Any] = {"id": widget_id, "label": label, "source": {SOURCE_HOMEASSISTANT: entity_id}}
    device_class = state.attributes.get("device_class") if state else None
    if domain in DOMAIN_WIDGETS:
        widget["type"] = DOMAIN_WIDGETS[domain]
    elif domain == "sensor" and device_class == "power":
        widget["type"] = "energy"
    elif domain in PRESS_SERVICES:
        widget.update(type="button", action="press")
        icon = entity_icon(hass, state) or DOMAIN_ICONS.get(domain)  # buttons get no values: icon in the layout
        if icon:
            widget["icon"] = icon
    elif domain in SENSOR_DOMAINS:
        widget["type"] = "sensor"
    else:
        widget["type"] = "tile"
        if domain in TOGGLE_DOMAINS:
            widget["action"] = "toggle"
    return widget


def _widget_id(entity_id: str, used: set[str]) -> str:
    base = slugify(entity_id.split(".", 1)[1])[: MAX_ID_LEN - 3] or "w"
    candidate, n = base, 2
    while candidate in used:
        candidate, n = f"{base}_{n}", n + 1
    used.add(candidate)
    return candidate


def generate_layout(hass: HomeAssistant, entity_ids: list[str], title: str, clock: bool) -> dict[str, Any]:
    """Pages of 4 x 3 cells: an optional clock (2 x 2) on the first page, then one cell per entity."""
    used: set[str] = {"clock"}
    pages: list[dict[str, Any]] = []
    queue = list(entity_ids)
    while (queue or not pages) and len(pages) < MAX_PAGES:
        number = len(pages) + 1
        page: dict[str, Any] = {
            "id": "home" if number == 1 else f"page_{number}",
            "title": (title if number == 1 else f"{title} {number}")[:LABEL_LEN],
            "grid": {"cols": GRID_COLS, "rows": GRID_ROWS},
            "widgets": [],
        }
        taken: set[tuple[int, int]] = set()
        if number == 1 and clock:
            page["widgets"].append({"id": "clock", "type": "clock", "col": 0, "row": 0, "col_span": 2, "row_span": 2})
            taken |= {(0, 0), (1, 0), (0, 1), (1, 1)}
        for row in range(GRID_ROWS):
            for col in range(GRID_COLS):
                if (col, row) in taken or not queue:
                    continue
                entity_id = queue.pop(0)
                widget = _widget_for(hass, entity_id, _widget_id(entity_id, used))
                widget.update(col=col, row=row)
                page["widgets"].append(widget)
        pages.append(page)
    if queue:
        raise LayoutError(f"too many entities: {len(queue)} do not fit on {MAX_PAGES} pages")
    return {"home": "home", "pages": pages}


# Text lengths of the device in bytes (UTF-8); it cuts longer texts, possibly inside a character
MAX_TITLE_BYTES = 39   # page title, widget label
MAX_TEXT_BYTES = 63    # static text of a widget


class LayoutChanged(LayoutError):
    """The layout on the device changed since the editor read it (e.g. edited in openHAB)."""


def clip_utf8(text: str, limit: int) -> str:
    """@text cut to at most @limit bytes of UTF-8, at a character boundary."""
    raw = text.encode()
    return text if len(raw) <= limit else raw[:limit].decode("utf-8", "ignore")


def normalize_layout(config: Any) -> Any:
    """``entity_id`` of a widget (short form on the configuration page and of earlier
    versions) becomes its Home Assistant source. Titles, labels and texts are cut to the
    lengths of the device here, so the device does not cut them inside a character."""
    if not isinstance(config, dict):
        return config
    for page in config.get("pages") or []:
        if isinstance(page, dict) and isinstance(page.get("title"), str):
            page["title"] = clip_utf8(page["title"], MAX_TITLE_BYTES)
    for widget in iter_widgets(config):
        if not isinstance(widget, dict):
            continue
        if "entity_id" in widget:
            entity_id = widget.pop("entity_id")
            source = widget.get("source") if isinstance(widget.get("source"), dict) else {}
            widget["source"] = {**source, SOURCE_HOMEASSISTANT: entity_id}
        if isinstance(widget.get("label"), str):
            widget["label"] = clip_utf8(widget["label"], MAX_TITLE_BYTES)
        if isinstance(widget.get("text"), str):
            widget["text"] = clip_utf8(widget["text"], MAX_TEXT_BYTES)
    return config


def check_config(hass: HomeAssistant, config: Any, info: dict[str, Any] | None = None) -> None:
    """Rules of the device plus the entities: raises LayoutError with a message for the user."""
    validate_layout(config, info)
    for widget in iter_widgets(config):
        main, fields = source_refs(widget, SOURCE_HOMEASSISTANT)
        for entity_id in ([main] if main else []) + list(fields.values()):
            if "." not in entity_id:
                raise LayoutError(f"widget '{widget['id']}': {entity_id} is not an entity id like light.desk")
        if main and widget.get("action") == "toggle" and main.split(".", 1)[0] in PRESS_SERVICES:
            raise LayoutError(f"widget '{widget['id']}': {main} cannot be toggled, use action press")


# ---------------------------------------------------------------------------
# Values of the predefined widgets
# ---------------------------------------------------------------------------
def _number(value: Any) -> float | int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else round(number, 2)


def _with_unit(state: State) -> str:
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    return f"{state.state} {unit}" if unit else state.state


def _location(hass: HomeAssistant, state: State) -> str:
    german = (hass.config.language or "en").startswith("de")
    if state.state == "home":
        return "Zuhause" if german else "Home"
    if state.state == "not_home":
        return "Unterwegs" if german else "Away"
    zone = hass.states.get(f"zone.{state.state}")
    return zone.name if zone else state.state


def _field_value(hass: HomeAssistant, field: str, state: State | None) -> Any:
    """The value of one field from the entity given for it."""
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    if field in BOOL_FIELDS:
        return state.state in ("on", "true", "charging", "home")
    if field == "location":
        return _location(hass, state)
    if field == "brightness" and state.domain == "light":
        return _brightness(state)
    if field in ("current", "temperature") and state.domain == "climate":
        return _number(state.attributes.get("current_temperature"))
    if field == "target" and state.domain in ("climate", "water_heater"):
        return _number(state.attributes.get("temperature"))
    if field == "position" and state.domain == "cover":
        return _number(state.attributes.get("current_position"))
    if field == "state":
        return state.state
    if field in NUMBER_FIELDS:
        number = _number(state.state)
        return number if number is not None else state.state
    return _with_unit(state) if field in ("range", "today", "wind") else state.state


def _brightness(state: State) -> int | None:
    value = state.attributes.get("brightness")
    return round(value * 100 / 255) if isinstance(value, (int, float)) and state.state == "on" else None


def _entity_fields(hass: HomeAssistant, widget_type: str, state: State) -> dict[str, Any]:
    """The fields of @widget_type from one entity (state and attributes)."""
    a = state.attributes
    if widget_type == "light":
        fields: dict[str, Any] = {"state": state.state, "brightness": _brightness(state)}
        if COLOR_MODES & set(a.get("supported_color_modes") or ()):
            fields["color"] = _hex(a.get("rgb_color")) or "#ffffff"  # off: no rgb_color
        return fields
    if widget_type == "switch":
        return {"state": state.state}
    if widget_type == "thermostat":
        modes = a.get("hvac_modes") if state.domain == "climate" else None
        return {"current": _number(a.get("current_temperature")), "target": _number(a.get("temperature")),
                "mode": state.state, "action": a.get("hvac_action"),
                "min": _number(a.get("min_temp")), "max": _number(a.get("max_temp")),
                "step": _number(a.get("target_temp_step")),
                "modes": ",".join(str(m) for m in modes) if isinstance(modes, list) and modes else None}
    if widget_type == "climate":
        if state.domain == "climate":
            return {"temperature": _number(a.get("current_temperature")), "humidity": _number(a.get("current_humidity"))}
        return {"temperature": _number(state.state)}
    if widget_type == "cover":
        return {"state": state.state, "position": _number(a.get("current_position"))}
    if widget_type == "weather":
        wind = a.get("wind_speed")
        return {"condition": state.state, "temperature": _number(a.get("temperature")),
                "humidity": _number(a.get("humidity")),
                "wind": f"{wind} {a.get('wind_speed_unit') or ''}".strip() if wind is not None else None}
    if widget_type == "media":
        volume = a.get("volume_level")
        return {"state": state.state, "title": a.get("media_title"), "artist": a.get("media_artist"),
                "volume": round(volume * 100) if isinstance(volume, (int, float)) else None}
    first = widget_fields(widget_type)[:1]
    return {first[0]: _field_value(hass, first[0], state)} if first else {}


def _unit(hass: HomeAssistant, widget_type: str, state: State | None) -> str | None:
    if widget_type in ("thermostat", "weather") or (widget_type == "climate" and state and state.domain == "climate"):
        unit = state.attributes.get("temperature_unit") if state and widget_type == "weather" else None
        return unit or hass.config.units.temperature_unit
    return state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None


# ---------------------------------------------------------------------------
# Synchronisation
# ---------------------------------------------------------------------------
class DisplaySync:
    """Answers the requests of one display device and runs its controls."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, device: WbSmarthomeDevice) -> None:
        self.hass = hass
        self.entry = entry
        self.device = device
        self.info: dict[str, Any] | None = None  # Display.GetInfo; None: no display (or not reached yet)
        self.layout: dict[str, Any] | None = None  # as stored on the device (Display.GetLayout)
        self._widgets: dict[str, dict[str, Any]] = {}  # widgets with a Home Assistant source
        self._watch: set[str] = set()
        self._by_entity: dict[str, set[str]] = {}  # entities of the watched widgets
        self._pending: set[str] = set()
        self._forecasts: dict[str, tuple[float, list[str]]] = {}
        self._unsubs: list[CALLBACK_TYPE] = []
        self._unsub_states: CALLBACK_TYPE | None = None
        self._unsub_flush: CALLBACK_TYPE | None = None
        self._lock = asyncio.Lock()

    def _index(self) -> None:
        self._widgets = {
            w["id"]: w for w in iter_widgets(self.layout or {})
            if w.get("type") != "clock" and "text" not in w and any(source_refs(w, SOURCE_HOMEASSISTANT))
        }

    def _shows_value(self, widget_id: str) -> bool:
        """Buttons only start their source, clocks have none."""
        widget = self._widgets.get(widget_id)
        return widget is not None and widget.get("type") not in ("clock", "button")

    def _entities(self, widget: dict[str, Any]) -> set[str]:
        main, fields = source_refs(widget, SOURCE_HOMEASSISTANT)
        return ({main} if main else set()) | set(fields.values())

    @callback
    def start(self) -> None:
        self.hass.data.setdefault(DATA_DISPLAY, {})[self.entry.entry_id] = self
        self._unsubs.append(self.device.subscribe_availability(self._availability_changed))
        self._unsubs.append(self.device.subscribe_notification(self._on_notification))
        if self.device.connected:
            self.entry.async_create_background_task(self.hass, self.async_sync(), "wb_smarthome display sync")

    @callback
    def stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._stop_tracking()
        self.hass.data.get(DATA_DISPLAY, {}).pop(self.entry.entry_id, None)

    def _stop_tracking(self) -> None:
        if self._unsub_states:
            self._unsub_states()
            self._unsub_states = None
        if self._unsub_flush:
            self._unsub_flush()
            self._unsub_flush = None
        self._pending.clear()
        self._by_entity = {}

    @callback
    def _availability_changed(self, *_args: object) -> None:
        if self.device.connected:
            # (Re)connected or woken up: read the layout; the device asks for the values then
            self.entry.async_create_background_task(self.hass, self.async_sync(), "wb_smarthome display sync")
        else:
            self._stop_tracking()

    async def async_sync(self) -> None:
        """Read the layout from the device (it sends Display.Request afterwards)."""
        async with self._lock:
            try:
                await self._read()
                if self.info is None:
                    return
                await self._migrate_options()
                if "request_interval_s" not in self.info:
                    # Firmware without Display.Request: send everything and follow it
                    every = list(self._widgets)
                    await self._answer(DisplayRequest("connect", 0, "", every, every))
            except WbSmarthomeError as err:
                _LOGGER.warning("%s: display not updated: %s", self.device.host, err)

    async def _read(self) -> None:
        self.info = await self.device.display_info()
        if self.info is None:
            self._stop_tracking()
            return
        self.layout = await self.device.get_display_layout() or None
        self._index()

    async def _migrate_options(self) -> None:
        """Earlier versions kept the layout in the options: write it to the device once, then drop it."""
        old = self.entry.options.get(CONF_DISPLAY)
        if not old:
            return
        try:
            await self._write(normalize_layout(dict(old)))
        except (LayoutError, RpcError) as err:
            _LOGGER.warning("%s: stored display layout not taken over: %s", self.device.host, err)
        options = {k: v for k, v in self.entry.options.items() if k != CONF_DISPLAY}
        self.hass.config_entries.async_update_entry(self.entry, options=options)

    async def _write(self, layout: dict[str, Any]) -> None:
        merged = merge_sources(layout, self.layout, SOURCE_HOMEASSISTANT)
        validate_layout(merged, self.info)
        stored = device_layout(merged)
        await self.device.set_display_layout(stored)
        self.layout = stored
        self._index()

    async def async_refresh(self) -> None:
        """Read info and layout from the device again (layout editor: start from what it shows)."""
        async with self._lock:
            await self._read()

    async def async_write_layout(self, layout: dict[str, Any], base_version: int | None = None) -> None:
        """Configuration page: store an edited layout on the device (with the sources of other
        systems kept). Raises LayoutError, RpcError (rejected) or WbSmarthomeError (not reachable).
        The device asks for the values of the new layout; it announces new entities (page
        options) afterwards and the entry reloads.

        @base_version: version of the layout the edit started from (layout editor). If the
        device has another one now, LayoutChanged is raised and nothing is written, so changes
        of other systems (openHAB) made in the meantime are not overwritten."""
        async with self._lock:
            if self.info is None:
                self.info = await self.device.display_info()
            if base_version is not None:
                self.layout = await self.device.get_display_layout() or None
                self._index()
                if (self.layout or {}).get("version", 0) != base_version:
                    raise LayoutChanged("The layout on the device was changed in the meantime (e.g. in openHAB). "
                                        "Discard your changes to load it again.")
            elif self.layout is None:
                self.layout = await self.device.get_display_layout() or None
            await self._write(layout)

    # ------------------------------------------------------------------
    # Requests of the device
    # ------------------------------------------------------------------
    @callback
    def _on_notification(self, method: str, params: dict[str, Any]) -> None:
        if method == NOTIFY_DISPLAY_REQUEST:
            request = parse_request(params)
            if request is not None:
                self.entry.async_create_background_task(
                    self.hass, self._handle_request(request), "wb_smarthome display request")
        elif method == NOTIFY_DISPLAY_ACTION:
            self._on_action(params)

    async def _handle_request(self, request: DisplayRequest) -> None:
        async with self._lock:  # after a running sync: the layout is known then
            try:
                if self.layout is None or request.layout_version != self.layout.get("version", 0):
                    await self._read()  # changed by another system (openHAB) or not read yet
                    if self.info is None:
                        return
                await self._answer(request)
            except WbSmarthomeError as err:
                _LOGGER.debug("%s: request not answered: %s", self.device.host, err)

    async def _answer(self, request: DisplayRequest) -> None:
        """Values of the requested widgets with Home Assistant sources; follow the watched ones."""
        self._follow(request.watch)
        values = [await self._value(wid) for wid in request.widgets if self._shows_value(wid)]
        if values:
            await self.device.set_display_values(values)

    def _follow(self, watch: list[str]) -> None:
        self._watch = {wid for wid in watch if self._shows_value(wid)}
        by_entity: dict[str, set[str]] = {}
        for wid in self._watch:
            for entity_id in self._entities(self._widgets[wid]):
                by_entity.setdefault(entity_id, set()).add(wid)
        if by_entity.keys() == self._by_entity.keys():
            self._by_entity = by_entity
            return
        self._stop_tracking()
        self._by_entity = by_entity
        if by_entity:
            self._unsub_states = async_track_state_change_event(self.hass, list(by_entity), self._state_changed)

    async def _value(self, widget_id: str) -> dict[str, Any]:
        widget = self._widgets[widget_id]
        wtype = widget.get("type", "")
        main, field_refs = source_refs(widget, SOURCE_HOMEASSISTANT)
        main_state = self.hass.states.get(main) if main else None
        if wtype in ("tile", "sensor", "text", "button"):
            value: dict[str, Any] = {"widget": widget_id, **format_value(self.hass, main_state)}
            icon = entity_icon(self.hass, main_state)
            if icon:
                value["icon"] = icon
            return value

        fields: dict[str, Any] = {}
        if main_state is not None and main_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            fields.update(_entity_fields(self.hass, wtype, main_state))
            if wtype == "weather":
                fields.update(await self._forecast(main_state))
        elif main:
            fields[widget_fields(wtype)[0]] = NO_VALUE
        unit_state = main_state
        for field, entity_id in field_refs.items():
            state = self.hass.states.get(entity_id)
            fields[field] = _field_value(self.hass, field, state)
            if field == widget_fields(wtype)[0]:
                unit_state = state
            if state is not None and wtype == "thermostat":
                if field == "mode" and isinstance(state.attributes.get("options"), list):  # select, input_select
                    fields.setdefault("modes", ",".join(str(o) for o in state.attributes["options"]))
                if field == "target" and state.domain in ("number", "input_number"):  # its limits
                    for key, attr in (("min", "min"), ("max", "max"), ("step", "step")):
                        fields.setdefault(key, _number(state.attributes.get(attr)))
        first = widget_fields(wtype)[0]
        if fields.get(first) is None:
            fields[first] = NO_VALUE if first in fields else None
        # only an icon of its own: otherwise the device shows the one of the type and state
        return value_entry(widget, fields, unit=_unit(self.hass, wtype, unit_state),
                           icon=entity_icon(self.hass, main_state or unit_state, fallback=False))

    async def _forecast(self, state: State) -> dict[str, str]:
        """day1..day3 of a weather entity, from weather.get_forecasts (cached)."""
        cached = self._forecasts.get(state.entity_id)
        if cached is None or time.monotonic() - cached[0] > FORECAST_CACHE_SECONDS:
            days: list[str] = []
            try:
                response = await self.hass.services.async_call(
                    "weather", "get_forecasts", {ATTR_ENTITY_ID: state.entity_id, "type": "daily"},
                    blocking=True, return_response=True)
                names = WEEKDAYS["de" if (self.hass.config.language or "").startswith("de") else "en"]
                for item in ((response or {}).get(state.entity_id) or {}).get("forecast", [])[:3]:
                    when = dt_util.parse_datetime(str(item.get("datetime", "")))
                    day = names[dt_util.as_local(when).weekday()] if when else ""
                    days.append(forecast_day(day, str(item.get("condition", "")), item.get("temperature"),
                                             item.get("templow")))
            except (HomeAssistantError, ValueError) as err:
                _LOGGER.debug("%s: no forecast: %s", state.entity_id, err)
            cached = (time.monotonic(), days)
            self._forecasts[state.entity_id] = cached
        return {f"day{i + 1}": day for i, day in enumerate(cached[1])}

    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        self._pending.update(self._by_entity.get(event.data["entity_id"], ()))
        if self._unsub_flush is None:
            self._unsub_flush = async_call_later(self.hass, DEBOUNCE_SECONDS, self._flush)

    @callback
    def _flush(self, _now: object) -> None:
        self._unsub_flush = None
        widget_ids, self._pending = sorted(self._pending), set()
        widget_ids = [wid for wid in widget_ids if wid in self._watch]
        if widget_ids and self.device.connected:
            self.entry.async_create_background_task(self.hass, self._send(widget_ids), "wb_smarthome display values")

    async def _send(self, widget_ids: list[str]) -> None:
        try:
            values = [await self._value(wid) for wid in widget_ids if wid in self._widgets]
            if values:
                await self.device.set_display_values(values)
        except WbSmarthomeError as err:
            _LOGGER.debug("%s: values not sent (%s), sent again on the next request", self.device.host, err)

    # ------------------------------------------------------------------
    # Taps and controls (Display.Action)
    # ------------------------------------------------------------------
    @callback
    def _on_action(self, params: dict[str, Any]) -> None:
        widget_id, action, value = params.get("widget"), params.get("action"), params.get("value")
        option = params.get("option") if isinstance(params.get("option"), str) else None
        widget = self._widgets.get(widget_id) if isinstance(widget_id, str) else None
        call = self._service_for(widget, action, value, option) if widget else None
        if call is None:
            _LOGGER.debug("%s: ignoring %s on widget %s", self.device.host, action, widget_id)
            return
        domain, service, data = call
        self.entry.async_create_background_task(
            self.hass, self._call(domain, service, data), "wb_smarthome display action")

    async def _call(self, domain: str, service: str, data: dict[str, Any]) -> None:
        try:
            await self.hass.services.async_call(domain, service, data, blocking=True)
        except HomeAssistantError as err:
            _LOGGER.warning("%s: %s.%s failed: %s", self.device.host, domain, service, err)

    def _service_for(self, widget: dict[str, Any], action: Any, value: Any,
                     option: str | None = None) -> tuple[str, str, dict[str, Any]] | None:
        """The service for @action on @widget, or None if the widget does not have it."""
        wtype = widget.get("type", "")
        allowed = WIDGETS.get(wtype, {}).get("controls") or ((widget.get("action"),) if widget.get("action") else ())
        if action not in allowed or action == "page":
            return None
        main, fields = source_refs(widget, SOURCE_HOMEASSISTANT)
        first = widget_fields(wtype)[:1]
        target = main or (fields.get(first[0]) if first else None)
        number = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

        if action == "toggle":
            return ("homeassistant", "toggle", {ATTR_ENTITY_ID: target}) if target else None
        if action == "press":
            if not target:
                return None
            domain, service = PRESS_SERVICES.get(target.split(".", 1)[0], ("homeassistant", "turn_on"))
            return domain, service, {ATTR_ENTITY_ID: target}
        if action == "set" and number is not None:
            if wtype == "light" and target:
                return "light", "turn_on", {ATTR_ENTITY_ID: target, "brightness_pct": max(1, min(100, round(number)))}
            if wtype == "thermostat":
                entity = fields.get("target") or main
                if not entity:
                    return None
                domain = entity.split(".", 1)[0]
                if domain in ("number", "input_number"):
                    return domain, "set_value", {ATTR_ENTITY_ID: entity, "value": number}
                service_domain = "water_heater" if domain == "water_heater" else "climate"
                return service_domain, "set_temperature", {ATTR_ENTITY_ID: entity, "temperature": number}
            percent = max(0, min(100, round(number)))
            if wtype == "cover":
                entity = fields.get("position") or target
                if entity and entity.split(".", 1)[0] in ("number", "input_number"):
                    return entity.split(".", 1)[0], "set_value", {ATTR_ENTITY_ID: entity, "value": percent}
                return ("cover", "set_cover_position", {ATTR_ENTITY_ID: entity, "position": percent}) if entity else None
            if wtype == "media":
                entity = fields.get("volume") or target
                if entity and entity.split(".", 1)[0] in ("number", "input_number"):
                    return entity.split(".", 1)[0], "set_value", {ATTR_ENTITY_ID: entity, "value": percent}
                return ("media_player", "volume_set",
                        {ATTR_ENTITY_ID: entity, "volume_level": percent / 100}) if entity else None
            return None
        if action == "mode" and option:
            entity = fields.get("mode") or main
            if not entity:
                return None
            domain = entity.split(".", 1)[0]
            if domain in ("select", "input_select"):
                return domain, "select_option", {ATTR_ENTITY_ID: entity, "option": option}
            return "climate", "set_hvac_mode", {ATTR_ENTITY_ID: entity, "hvac_mode": option}
        if action == "color" and wtype == "light":
            rgb = _rgb(option)
            entity = fields.get("color") or target
            return ("light", "turn_on", {ATTR_ENTITY_ID: entity, "rgb_color": rgb}) if rgb and entity else None
        cover = {"up": "open_cover", "down": "close_cover", "stop": "stop_cover"}
        if action in cover and target:
            return "cover", cover[action], {ATTR_ENTITY_ID: target}
        media = {"play_pause": "media_play_pause", "next": "media_next_track", "previous": "media_previous_track"}
        if action in media and target:
            return "media_player", media[action], {ATTR_ENTITY_ID: target}
        return None
