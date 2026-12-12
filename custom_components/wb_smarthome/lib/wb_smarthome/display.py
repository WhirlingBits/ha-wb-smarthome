"""Display devices (Tegulo): layout format, validation and the Display.* methods.

The device shows a layout of pages with widgets on a grid and **stores** it,
including the data source of every widget per smart home system: one
reference for the whole widget or one per field of its type
(``"source": {"homeassistant": "climate.office", "openhab": {"current":
"Office_Temp", "target": "Office_Setpoint"}}``, see :data:`WIDGETS`).

The device asks for values: it sends the notification ``Display.Request``
(:func:`parse_request`) after a client read the layout, after a new layout, when
a page is shown and regularly. Clients answer with ``Display.SetValues`` for the
requested widgets of their own sources and send the changes of the ``watch``
widgets until the next request. Taps and controls arrive as ``Display.Action``
(``{"widget", "action", "value"?, "option"?}``; ``option`` for ``mode`` and ``color``). Clients write the layout only when it is
edited, keeping the sources of the other systems (:func:`merge_sources`).
Specification: docs/display-api.md of the tegulo-firmware repository. The rules here are the same as in the
firmware (ui/core/tg_model.c), so a layout that passes :func:`validate_layout`
is accepted by the device.
"""

from __future__ import annotations

import json
import re
import zlib
from dataclasses import dataclass
from typing import Any

METHOD_DISPLAY_GET_INFO = "Display.GetInfo"
METHOD_DISPLAY_GET_LAYOUT = "Display.GetLayout"
METHOD_DISPLAY_SET_LAYOUT = "Display.SetLayout"
METHOD_DISPLAY_SET_VALUES = "Display.SetValues"
#: Notifications of the device
NOTIFY_DISPLAY_REQUEST = "Display.Request"
NOTIFY_DISPLAY_ACTION = "Display.Action"

#: Event entity of the device for taps of tiles and buttons (automations); NotifyEvent value = widget id.
#: Clients act on Display.Action, not on this event.
DISPLAY_ACTION_ENTITY = "display_action"

MAX_PAGES = 16
MAX_WIDGETS_PER_PAGE = 24
MAX_GRID = 8
MAX_ID_LEN = 23
MAX_STATE_LEN = 63
MAX_SOURCES = 4
MAX_SYSTEM_LEN = 15
MAX_SOURCE_LEN = 63
#: Bytes for the sources of all widgets (compact JSON + 1 each), Display.GetInfo "source_pool"
SOURCE_POOL = 32768
MAX_ENERGY_WIDGETS = 8
MAX_ATTR_LEN = 47
MAX_ICON_LEN = 31
#: Defaults of the firmware (Display.GetInfo "request_interval_s", "value_max_age_s")
REQUEST_INTERVAL_S = 60
VALUE_MAX_AGE_S = 180


#: Source keys of the integrations
SOURCE_HOMEASSISTANT = "homeassistant"
SOURCE_OPENHAB = "openhab"

#: The widget catalog (firmware ui/core/tg_model.c): fields, the first one is the state
#: and the others are "attrs" of Display.SetValues; controls the widget has itself.
WIDGETS: dict[str, dict[str, tuple[str, ...]]] = {
    "clock": {"fields": (), "controls": ()},
    "tile": {"fields": ("state",), "controls": ()},
    "sensor": {"fields": ("state",), "controls": ()},
    "text": {"fields": ("state",), "controls": ()},
    "button": {"fields": (), "controls": ()},
    "light": {"fields": ("state", "brightness", "color"), "controls": ("toggle", "set", "color")},
    "switch": {"fields": ("state",), "controls": ("toggle",)},
    "thermostat": {"fields": ("current", "target", "mode", "action", "min", "max", "step", "modes"),
                   "controls": ("set", "mode")},
    "climate": {"fields": ("temperature", "humidity", "co2"), "controls": ()},
    "cover": {"fields": ("state", "position"), "controls": ("up", "stop", "down", "set")},
    "weather": {"fields": ("condition", "temperature", "humidity", "wind", "day1", "day2", "day3"), "controls": ()},
    "energy": {"fields": ("power", "today"), "controls": ()},
    "media": {"fields": ("state", "title", "artist", "volume"), "controls": ("previous", "play_pause", "next", "set")},
    "car": {"fields": ("battery", "range", "charging", "plugged", "location"), "controls": ()},
}
WIDGET_TYPES = tuple(WIDGETS)
#: Actions of a layout ("action" of a widget without own controls)
ACTIONS = ("toggle", "press", "page")
#: Controls of the predefined widgets (Display.Action)
CONTROL_ACTIONS = ("set", "up", "down", "stop", "play_pause", "next", "previous", "mode", "color")
#: Actions the client executes (``page`` is handled on the device)
CLIENT_ACTIONS = ("toggle", "press", *CONTROL_ACTIONS)

_ID = re.compile(r"^[a-z0-9_]{1,%d}$" % MAX_ID_LEN)

#: Keys of a widget that the device knows; everything else is removed by :func:`device_layout`.
_WIDGET_KEYS = ("id", "type", "label", "col", "row", "col_span", "row_span", "action", "target_page", "text",
                "icon", "source")
_SYSTEM = re.compile(r"^[a-z0-9_]{1,%d}$" % MAX_SYSTEM_LEN)
_PAGE_KEYS = ("id", "title", "nav", "grid")


class LayoutError(ValueError):
    """The layout breaks a rule of the device; the message names the page or widget."""


def _compact(value: Any) -> bytes:
    """JSON as the device keeps it (cJSON_PrintUnformatted)."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def _ref_ok(ref: Any) -> bool:
    return isinstance(ref, str) and 1 <= len(ref.encode()) <= MAX_SOURCE_LEN


def _check_source(wid: str, wtype: str, source: Any) -> None:
    if not isinstance(source, dict):
        raise LayoutError(f"widget '{wid}': source must be an object (system: reference)")
    if len(source) > MAX_SOURCES:
        raise LayoutError(f"widget '{wid}': at most {MAX_SOURCES} sources")
    fields = WIDGETS[wtype]["fields"]
    for system, ref in source.items():
        if not _SYSTEM.match(system):
            raise LayoutError(f"widget '{wid}': invalid source system '{system}'")
        if isinstance(ref, dict):
            if not ref:
                raise LayoutError(f"widget '{wid}': source of {system} has no fields")
            for field, field_ref in ref.items():
                if field not in fields:
                    raise LayoutError(f"widget '{wid}': a {wtype} has no field '{field}' ({', '.join(fields)})")
                if not _ref_ok(field_ref):
                    raise LayoutError(f"widget '{wid}': source of {system}.{field} must be text of "
                                      f"1..{MAX_SOURCE_LEN} characters")
        elif not _ref_ok(ref):
            raise LayoutError(f"widget '{wid}': source of {system} must be text of 1..{MAX_SOURCE_LEN} "
                              f"characters or an object of fields")


def _int(value: Any, default: int, low: int, high: int, what: str) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise LayoutError(f"{what} must be an integer {low}..{high}")
    return value


def validate_layout(layout: Any, info: dict[str, Any] | None = None) -> None:
    """Raise :class:`LayoutError` when the device would reject @layout.

    @info: Display.GetInfo of the device; its limits (``max_pages``,
    ``max_widgets_per_page``) apply instead of the defaults, e.g. for boards
    without PSRAM.
    """
    max_pages = int((info or {}).get("max_pages") or MAX_PAGES)
    max_widgets = int((info or {}).get("max_widgets_per_page") or MAX_WIDGETS_PER_PAGE)
    max_pool = int((info or {}).get("source_pool") or SOURCE_POOL)
    max_energy = int((info or {}).get("max_energy_widgets") or MAX_ENERGY_WIDGETS)
    energy = pool = 0
    if not isinstance(layout, dict):
        raise LayoutError("layout must be an object")
    pages = layout.get("pages")
    if not isinstance(pages, list) or not pages:
        raise LayoutError("pages must be a non-empty list")
    if len(pages) > max_pages:
        raise LayoutError(f"at most {max_pages} pages")

    page_ids: list[str] = []
    for index, page in enumerate(pages):
        if not isinstance(page, dict) or not isinstance(page.get("id"), str) or not _ID.match(page["id"]):
            raise LayoutError(f"page {index + 1}: id must be 1..{MAX_ID_LEN} characters of a-z, 0-9, _")
        if page["id"] in page_ids:
            raise LayoutError(f"page '{page['id']}': duplicate id")
        page_ids.append(page["id"])

    widget_ids: set[str] = set()
    any_nav = False
    for page in pages:
        pid = page["id"]
        grid = page.get("grid") or {}
        if not isinstance(grid, dict):
            raise LayoutError(f"page '{pid}': grid must be an object")
        cols = _int(grid.get("cols"), 4, 1, MAX_GRID, f"page '{pid}': grid cols")
        rows = _int(grid.get("rows"), 3, 1, MAX_GRID, f"page '{pid}': grid rows")
        any_nav |= page.get("nav", True) is not False
        widgets = page.get("widgets") or []
        if not isinstance(widgets, list):
            raise LayoutError(f"page '{pid}': widgets must be a list")
        if len(widgets) > max_widgets:
            raise LayoutError(f"page '{pid}': at most {max_widgets} widgets")
        for index, widget in enumerate(widgets):
            if not isinstance(widget, dict) or not isinstance(widget.get("id"), str) or not _ID.match(widget["id"]):
                raise LayoutError(f"page '{pid}', widget {index + 1}: id must be 1..{MAX_ID_LEN} characters of a-z, 0-9, _")
            wid = widget["id"]
            if wid in widget_ids:
                raise LayoutError(f"widget '{wid}': duplicate id")
            widget_ids.add(wid)
            if widget.get("type") not in WIDGET_TYPES:
                raise LayoutError(f"widget '{wid}': unknown type '{widget.get('type')}'")
            col = _int(widget.get("col"), 0, 0, MAX_GRID - 1, f"widget '{wid}': col")
            row = _int(widget.get("row"), 0, 0, MAX_GRID - 1, f"widget '{wid}': row")
            col_span = _int(widget.get("col_span"), 1, 1, MAX_GRID, f"widget '{wid}': col_span")
            row_span = _int(widget.get("row_span"), 1, 1, MAX_GRID, f"widget '{wid}': row_span")
            if col + col_span > cols or row + row_span > rows:
                raise LayoutError(f"widget '{wid}': outside the {cols}x{rows} grid")
            action = widget.get("action")
            if action is not None and action not in ACTIONS:
                raise LayoutError(f"widget '{wid}': unknown action '{action}'")
            wtype = widget["type"]
            icon = widget.get("icon")
            if icon is not None and (not isinstance(icon, str) or len(icon.encode()) > MAX_ICON_LEN):
                raise LayoutError(f"widget '{wid}': icon must be text of at most {MAX_ICON_LEN} characters (mdi:...)")
            if action is not None and WIDGETS[wtype]["controls"]:
                raise LayoutError(f"widget '{wid}': a {wtype} has its own controls, no action")
            if wtype == "energy":
                energy += 1
                if energy > max_energy:
                    raise LayoutError(f"widget '{wid}': at most {max_energy} energy widgets")
            if action == "page" and widget.get("target_page") not in page_ids:
                raise LayoutError(f"widget '{wid}': target page '{widget.get('target_page')}' not found")
            source = widget.get("source")
            if source is not None:
                _check_source(wid, wtype, source)
                if source:
                    pool += len(_compact(source)) + 1
                    if pool > max_pool:
                        raise LayoutError(f"widget '{wid}': sources of the layout exceed {max_pool} bytes")
    if not any_nav:
        raise LayoutError("at least one page must be in the navigation")
    home = layout.get("home")
    if home is not None and home not in page_ids:
        raise LayoutError(f"home page '{home}' not found")


def device_layout(config: dict[str, Any]) -> dict[str, Any]:
    """The layout for the device: only the keys it stores, ``version`` set to :func:`layout_version`."""
    pages = []
    for page in config.get("pages", []):
        p = {k: page[k] for k in _PAGE_KEYS if k in page}
        p["widgets"] = [{k: w[k] for k in _WIDGET_KEYS if k in w} for w in page.get("widgets") or []]
        pages.append(p)
    layout: dict[str, Any] = {"pages": pages}
    if config.get("home"):
        layout["home"] = config["home"]
    layout["version"] = layout_version(layout)
    return layout


def layout_version(layout: dict[str, Any]) -> int:
    """Version that changes with the content of @layout (CRC-32, ``version`` itself ignored)."""
    content = {k: v for k, v in layout.items() if k != "version"}
    return zlib.crc32(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()) & 0x7FFFFFFF


def widget_source(widget: dict[str, Any], system: str) -> str | dict[str, str] | None:
    """The source of @widget for @system: a reference (entity id, item name, ...),
    an object of references per field, or None."""
    source = widget.get("source")
    return source.get(system) if isinstance(source, dict) else None


def source_refs(widget: dict[str, Any], system: str) -> tuple[str | None, dict[str, str]]:
    """(reference for the whole widget, references per field) of @widget for @system.

    ``{"homeassistant": "climate.office"}`` -> ``("climate.office", {})``;
    ``{"openhab": {"current": "T", "target": "S"}}`` -> ``(None, {"current": "T", "target": "S"})``.
    """
    ref = widget_source(widget, system)
    if isinstance(ref, str):
        return ref, {}
    if isinstance(ref, dict):
        return None, {k: v for k, v in ref.items() if isinstance(v, str)}
    return None, {}


def widget_fields(widget_type: str) -> tuple[str, ...]:
    """Fields of @widget_type, the first one is the state."""
    return WIDGETS.get(widget_type, {}).get("fields", ())


def value_entry(widget: dict[str, Any], fields: dict[str, Any], unit: str | None = None,
                series: list[float] | None = None, icon: str | None = None) -> dict[str, Any]:
    """An entry of Display.SetValues from values per field of @widget's type: the first
    field becomes ``state``, the others ``attrs`` (None removes one). Texts are clipped."""
    names = widget_fields(widget.get("type", ""))
    entry: dict[str, Any] = {"widget": widget["id"]}
    attrs: dict[str, Any] = {}
    for name, value in fields.items():
        if names and name == names[0]:
            if value is not None:
                entry["state"] = clip_state(str(value))
        elif name in names:
            attrs[name] = _clip(value, MAX_ATTR_LEN) if isinstance(value, str) else value
    if attrs:
        entry["attrs"] = attrs
    if unit:
        entry["unit"] = unit
    if icon:
        entry["icon"] = icon[:MAX_ICON_LEN]
    if series is not None:
        entry["series"] = series
    return entry


def forecast_day(day: str, condition: str, high: Any, low: Any) -> str:
    """A day of the weather widget ("day1".."day3"): ``"Mo|rainy|14|8"``."""
    def num(value: Any) -> str:
        try:
            return str(round(float(value)))
        except (TypeError, ValueError):
            return "-"
    return _clip(f"{day}|{condition}|{num(high)}|{num(low)}", MAX_ATTR_LEN, ellipsis=False)


@dataclass
class DisplayRequest:
    """Params of the Display.Request notification of the device."""

    reason: str
    layout_version: int
    page: str
    widgets: list[str]
    watch: list[str]


def parse_request(params: Any) -> DisplayRequest | None:
    """The Display.Request of the device, or None if @params is malformed."""
    if not isinstance(params, dict):
        return None
    widgets, watch = params.get("widgets"), params.get("watch", [])
    if not isinstance(widgets, list) or not isinstance(watch, list):
        return None
    version = params.get("layout_version")
    return DisplayRequest(
        reason=str(params.get("reason", "refresh")),
        layout_version=version if isinstance(version, int) and not isinstance(version, bool) else 0,
        page=str(params.get("page", "")),
        widgets=[w for w in widgets if isinstance(w, str)],
        watch=[w for w in watch if isinstance(w, str)],
    )


def merge_sources(layout: dict[str, Any], current: dict[str, Any] | None, system: str) -> dict[str, Any]:
    """@layout (edited for @system) with the sources of the **other** systems taken from
    the layout the device has now (@current), for widgets with the same id. So Home
    Assistant and openHAB can share a display without removing each other's sources."""
    old = {w.get("id"): w for w in iter_widgets(current or {})}
    for widget in iter_widgets(layout):
        previous = old.get(widget.get("id"))
        others = {k: v for k, v in (previous or {}).get("source", {}).items() if k != system}
        if not others:
            continue
        mine = {k: v for k, v in (widget.get("source") or {}).items() if k == system}
        widget["source"] = {**others, **mine}
    return layout


def iter_widgets(layout: dict[str, Any]):
    """All widgets of all pages."""
    for page in layout.get("pages", []):
        yield from page.get("widgets") or []


def _clip(text: str, limit: int, ellipsis: bool = True) -> str:
    raw = text.encode()
    if len(raw) <= limit:
        return text
    if not ellipsis:
        return raw[:limit].decode(errors="ignore")
    return raw[: limit - 3].decode(errors="ignore") + "…"


def clip_state(text: str) -> str:
    """Values longer than the device keeps (63 bytes UTF-8) are cut, with an ellipsis."""
    return _clip(text, MAX_STATE_LEN)
