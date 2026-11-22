"""Displays (Tegulo): layout, values and taps between Home Assistant and the device.

The configuration (options key ``display``) is a layout of pages and widgets as
the device knows it, plus an ``entity_id`` per widget. The device only gets the
layout without the entities (wb_smarthome.display.device_layout); Home Assistant
keeps the mapping, sends the states of the bound entities as widget values and
runs the configured action when a widget is tapped (event entity
``display_action``, value = widget id). Nothing else can be triggered from the
device.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_ID, ATTR_UNIT_OF_MEASUREMENT, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import slugify

from .const import CONF_DISPLAY
from .lib.wb_smarthome import WbSmarthomeDevice, WbSmarthomeError
from .lib.wb_smarthome.display import (
    DISPLAY_ACTION_ENTITY,
    MAX_ID_LEN,
    MAX_PAGES,
    LayoutError,
    clip_state,
    device_layout,
    iter_widgets,
    validate_layout,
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
    widget: dict[str, Any] = {"id": widget_id, "label": label, "entity_id": entity_id}
    if domain in PRESS_SERVICES:
        widget.update(type="button", action="press")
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


def check_config(hass: HomeAssistant, config: Any) -> None:
    """Rules of the device plus the entities: raises LayoutError with a message for the user."""
    validate_layout(config)
    for widget in iter_widgets(config):
        entity_id = widget.get("entity_id")
        if entity_id is None:
            continue
        if not isinstance(entity_id, str) or "." not in entity_id:
            raise LayoutError(f"widget '{widget['id']}': entity_id must be an entity id like light.desk")
        if widget.get("action") == "toggle" and entity_id.split(".", 1)[0] in PRESS_SERVICES:
            raise LayoutError(f"widget '{widget['id']}': {entity_id} cannot be toggled, use action press")


# ---------------------------------------------------------------------------
# Synchronisation
# ---------------------------------------------------------------------------
class DisplaySync:
    """Keeps one display device in step with its configuration and the bound entities."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, device: WbSmarthomeDevice) -> None:
        self.hass = hass
        self.entry = entry
        self.device = device
        self.info: dict[str, Any] | None = None  # Display.GetInfo; None: no display (or not reached yet)
        self._config: dict[str, Any] | None = entry.options.get(CONF_DISPLAY)
        self._widgets: dict[str, dict[str, Any]] = {}
        self._by_entity: dict[str, list[str]] = {}
        self._pending: set[str] = set()
        self._unsubs: list[CALLBACK_TYPE] = []
        self._unsub_states: CALLBACK_TYPE | None = None
        self._unsub_flush: CALLBACK_TYPE | None = None
        self._lock = asyncio.Lock()
        self._index()

    @property
    def config(self) -> dict[str, Any] | None:
        return self._config

    def _index(self) -> None:
        self._widgets = {w["id"]: w for w in iter_widgets(self._config or {})}
        self._by_entity = {}
        for widget in self._widgets.values():
            if widget.get("entity_id") and widget.get("type") not in ("clock", "button"):
                self._by_entity.setdefault(widget["entity_id"], []).append(widget["id"])

    @callback
    def start(self) -> None:
        self.hass.data.setdefault(DATA_DISPLAY, {})[self.entry.entry_id] = self
        self._unsubs.append(self.device.subscribe_availability(self._availability_changed))
        self._unsubs.append(self.device.subscribe_event(self._on_event))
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

    @callback
    def _availability_changed(self, *_args: object) -> None:
        if self.device.connected:
            # (Re)connected or woken up: the device may have restarted with another layout
            self.entry.async_create_background_task(self.hass, self.async_sync(), "wb_smarthome display sync")

    async def async_set_config(self, config: dict[str, Any] | None) -> None:
        """New configuration from the options flow."""
        self._config = config
        self._index()
        await self.async_sync()

    async def async_sync(self) -> None:
        """Layout if the device has another version, then all values, then follow the entities."""
        async with self._lock:
            try:
                self.info = await self.device.display_info()
                if self.info is None or not self._config:
                    self._stop_tracking()
                    return
                layout = device_layout(self._config)
                if self.info.get("layout_version") != layout["version"]:
                    _LOGGER.debug("%s: sending layout version %s", self.device.host, layout["version"])
                    await self.device.set_display_layout(layout)
                    self.info["layout_version"] = layout["version"]
                self._stop_tracking()
                values = [self._value(wid) for ids in self._by_entity.values() for wid in ids]
                if values:
                    await self.device.set_display_values(values)
            except WbSmarthomeError as err:
                _LOGGER.warning("%s: display not updated: %s", self.device.host, err)
                return
            if self._by_entity:
                self._unsub_states = async_track_state_change_event(
                    self.hass, list(self._by_entity), self._state_changed
                )

    def _value(self, widget_id: str) -> dict[str, str]:
        entity_id = self._widgets[widget_id]["entity_id"]
        return {"widget": widget_id, **format_value(self.hass, self.hass.states.get(entity_id))}

    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        self._pending.update(self._by_entity.get(event.data["entity_id"], ()))
        if self._unsub_flush is None:
            self._unsub_flush = async_call_later(self.hass, DEBOUNCE_SECONDS, self._flush)

    @callback
    def _flush(self, _now: object) -> None:
        self._unsub_flush = None
        widget_ids, self._pending = sorted(self._pending), set()
        values = [self._value(wid) for wid in widget_ids if wid in self._widgets]
        if values and self.device.connected:
            self.entry.async_create_background_task(self.hass, self._send(values), "wb_smarthome display values")

    async def _send(self, values: list[dict[str, str]]) -> None:
        try:
            await self.device.set_display_values(values)
        except WbSmarthomeError as err:
            _LOGGER.debug("%s: values not sent (%s), sent again on reconnect", self.device.host, err)

    # ------------------------------------------------------------------
    # Taps
    # ------------------------------------------------------------------
    @callback
    def _on_event(self, entity_id: str, event: str, value: str | None) -> None:
        if entity_id != DISPLAY_ACTION_ENTITY or value is None:
            return
        widget = self._widgets.get(value)
        target = widget.get("entity_id") if widget else None
        if widget is None or target is None or widget.get("action") != event:
            _LOGGER.debug("%s: ignoring %s on widget %s", self.device.host, event, value)
            return
        domain = target.split(".", 1)[0]
        if event == "toggle":
            service = ("homeassistant", "toggle")
        elif event == "press":
            service = PRESS_SERVICES.get(domain, ("homeassistant", "turn_on"))
        else:
            return
        self.entry.async_create_background_task(
            self.hass,
            self.hass.services.async_call(service[0], service[1], {ATTR_ENTITY_ID: target}, blocking=False),
            "wb_smarthome display action",
        )
