"""Hub connection: devices connect to Home Assistant (protocol section 13.2).

Sleeping (battery) devices connect to ``/api/wb_smarthome/ws`` on every
wake-up. The endpoint is served by the HTTP server of Home Assistant; each
device authenticates with a token the integration created for it.
"""

from __future__ import annotations

import logging

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import DATA_HUB, DOMAIN, HUB_PATH
from .lib.wb_smarthome import WbSmarthomeDevice, WbSmarthomeError, WbSmarthomeHub

_LOGGER = logging.getLogger(__name__)


class WbSmarthomeHubView(HomeAssistantView):
    """WebSocket endpoint for devices. Authentication: per device token (not a HA user)."""

    url = HUB_PATH
    name = "api:wb_smarthome:hub"
    requires_auth = False

    def __init__(self, hub: WbSmarthomeHub) -> None:
        self._hub = hub

    async def get(self, request: web.Request) -> web.StreamResponse:
        return await self._hub.handle(request)


@callback
def async_get_hub(hass: HomeAssistant) -> WbSmarthomeHub:
    """The hub of this Home Assistant instance, registered on first use."""
    data = hass.data.setdefault(DOMAIN, {})
    hub = data.get(DATA_HUB)
    if hub is None:
        hub = data[DATA_HUB] = WbSmarthomeHub()
        hass.http.register_view(WbSmarthomeHubView(hub))
    return hub


def hub_url(hass: HomeAssistant) -> str | None:
    """ws:// URL of the endpoint in the local network, None if Home Assistant has no internal URL."""
    try:
        base = get_url(hass, allow_external=False, allow_cloud=False, prefer_external=False)
    except NoURLAvailableError:
        return None
    return base.replace("https://", "wss://", 1).replace("http://", "ws://", 1).rstrip("/") + HUB_PATH


async def async_configure_hub(hass: HomeAssistant, device: WbSmarthomeDevice, token: str) -> bool:
    """Tell an awake device to connect to this Home Assistant. Returns False if not possible."""
    url = hub_url(hass)
    if url is None:
        _LOGGER.warning(
            "%s sleeps between wake-ups but Home Assistant has no internal URL (Settings > System > Network): "
            "it is only reached when it announces itself with mDNS",
            device.host,
        )
        return False
    if url.startswith("wss://"):
        _LOGGER.warning(
            "%s will connect to %s: the device must trust the certificate of Home Assistant (firmware with "
            "the certificate bundle, a public certificate). Prefer an http:// internal URL in the local network",
            device.host, url,
        )
    try:
        # Always set it: the device does not reveal its token, an old one (e.g. of a deleted entry) would lock us out
        await device.set_hub(url, token)
        _LOGGER.info("%s connects to %s on every wake-up", device.host, url)
        return True
    except WbSmarthomeError as err:
        _LOGGER.warning("Could not configure the hub connection of %s: %s", device.host, err)
        return False
