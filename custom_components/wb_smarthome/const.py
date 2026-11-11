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
