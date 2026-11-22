"""Display devices (Tegulo): layout format, validation and the Display.* methods.

The device shows a layout of pages with widgets on a grid and **stores** it,
including the data source of every widget per smart home system
(``"source": {"homeassistant": "light.desk", "openhab": "Desk_Light"}``).
Clients read the layout from the device (Display.GetLayout), send the values
of their own sources and handle taps (event entity ``display_action``, value =
widget id); they write the layout only when it is edited, keeping the sources
of the other systems (:func:`merge_sources`). Specification: docs/display-api.md
of the tegulo-firmware repository. The rules here are the same as in the
firmware (ui/core/tg_model.c), so a layout that passes :func:`validate_layout`
is accepted by the device.
"""

from __future__ import annotations

import json
import re
import zlib
from typing import Any

METHOD_DISPLAY_GET_INFO = "Display.GetInfo"
METHOD_DISPLAY_GET_LAYOUT = "Display.GetLayout"
METHOD_DISPLAY_SET_LAYOUT = "Display.SetLayout"
METHOD_DISPLAY_SET_VALUES = "Display.SetValues"

#: Event entity of the device for taps; NotifyEvent value = widget id
DISPLAY_ACTION_ENTITY = "display_action"

MAX_PAGES = 16
MAX_WIDGETS_PER_PAGE = 24
MAX_GRID = 8
MAX_ID_LEN = 23
MAX_STATE_LEN = 63
MAX_SOURCES = 2
MAX_SYSTEM_LEN = 15
MAX_SOURCE_LEN = 63

#: The device greys out values not renewed for this time (default of the firmware,
#: Display.GetInfo "value_max_age_s"); clients send all values regularly.
VALUE_MAX_AGE_S = 180
#: How often clients send all values: every minute, at most a third of the age
REFRESH_SECONDS = 60


def refresh_interval(info: dict[str, Any] | None) -> int:
    """Seconds between two full value updates for a device with @info (Display.GetInfo)."""
    age = int((info or {}).get("value_max_age_s") or VALUE_MAX_AGE_S)
    return max(5, min(REFRESH_SECONDS, age // 3))


#: Source keys of the integrations
SOURCE_HOMEASSISTANT = "homeassistant"
SOURCE_OPENHAB = "openhab"

WIDGET_TYPES = ("clock", "tile", "sensor", "text", "button")
ACTIONS = ("toggle", "press", "page")
#: Actions the client executes (``page`` is handled on the device)
CLIENT_ACTIONS = ("toggle", "press")

_ID = re.compile(r"^[a-z0-9_]{1,%d}$" % MAX_ID_LEN)

#: Keys of a widget that the device knows; everything else is removed by :func:`device_layout`.
_WIDGET_KEYS = ("id", "type", "label", "col", "row", "col_span", "row_span", "action", "target_page", "text",
                "source")
_SYSTEM = re.compile(r"^[a-z0-9_]{1,%d}$" % MAX_SYSTEM_LEN)
_PAGE_KEYS = ("id", "title", "nav", "grid")


class LayoutError(ValueError):
    """The layout breaks a rule of the device; the message names the page or widget."""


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
            if action == "page" and widget.get("target_page") not in page_ids:
                raise LayoutError(f"widget '{wid}': target page '{widget.get('target_page')}' not found")
            source = widget.get("source")
            if source is not None:
                if not isinstance(source, dict):
                    raise LayoutError(f"widget '{wid}': source must be an object (system: id)")
                if len(source) > MAX_SOURCES:
                    raise LayoutError(f"widget '{wid}': at most {MAX_SOURCES} sources")
                for system, ref in source.items():
                    if not _SYSTEM.match(system):
                        raise LayoutError(f"widget '{wid}': invalid source system '{system}'")
                    if not isinstance(ref, str) or not 1 <= len(ref.encode()) <= MAX_SOURCE_LEN:
                        raise LayoutError(f"widget '{wid}': source of {system} must be text of "
                                          f"1..{MAX_SOURCE_LEN} characters")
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


def widget_source(widget: dict[str, Any], system: str) -> str | None:
    """The source (entity id, item name, ...) of @widget for @system, or None."""
    source = widget.get("source")
    return source.get(system) if isinstance(source, dict) else None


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


def clip_state(text: str) -> str:
    """Values longer than the device keeps (63 bytes UTF-8) are cut, with an ellipsis."""
    raw = text.encode()
    if len(raw) <= MAX_STATE_LEN:
        return text
    return raw[: MAX_STATE_LEN - 3].decode(errors="ignore") + "…"
