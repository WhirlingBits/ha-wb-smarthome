"""Constants of the WB Smarthome integration."""

from __future__ import annotations

DOMAIN = "wb_smarthome"
DEFAULT_PORT = 80

# Hub connection: sleeping devices (and optionally always-on devices) connect to Home Assistant
HUB_PATH = "/api/wb_smarthome/ws"
CONF_HUB_TOKEN = "hub_token"

DATA_HUB = "hub"

# Firmware updates (protocol section 14)
CONF_FIRMWARE_URL = "firmware_url"          # manifest
CONF_FIRMWARE_HEADER = "firmware_header"    # optional "Name: value" for the registry
FIRMWARE_PATH = "/api/wb_smarthome/firmware/{token}"
FIRMWARE_TTL = 7 * 24 * 3600                # sleeping devices fetch it at a later wake-up
FIRMWARE_SCAN_INTERVAL = 6 * 3600
# Displays (Tegulo): the layout is stored on the device. Earlier versions kept it in
# the options under this key; display_sync.py moves it to the device once.
CONF_DISPLAY = "display"

STORAGE_VERSION = 1
SAVE_DELAY = 10


def safe_url(url: str | None) -> str | None:
    """A URL from the device only if it is http(s) with a host (Home Assistant rejects others, and the
    overview page must not link to e.g. javascript:)."""
    from yarl import URL  # noqa: PLC0415

    if not url:
        return None
    try:
        parsed = URL(url)
    except ValueError:
        return None
    return url if parsed.scheme in ("http", "https") and parsed.host else None
