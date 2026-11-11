"""Constants of the WB Smarthome integration."""

from __future__ import annotations

DOMAIN = "wb_smarthome"
DEFAULT_PORT = 80

# Hub connection: sleeping devices (and optionally always-on devices) connect to Home Assistant
HUB_PATH = "/api/wb_smarthome/ws"
CONF_HUB_TOKEN = "hub_token"

DATA_HUB = "hub"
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
