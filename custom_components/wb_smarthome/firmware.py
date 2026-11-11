"""Firmware updates (protocol section 14): Home Assistant serves verified images to its devices.

Home Assistant downloads the image of the manifest (with the credentials of the
registry, if needed), checks size and SHA-256, and serves it under
``/api/wb_smarthome/firmware/<token>``. The device downloads it from there with
Sys.Update: devices never need credentials of the registry, and sleeping devices
fetch it at their next wake-up.
"""

from __future__ import annotations

import logging
import secrets
import time
from dataclasses import dataclass

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .const import DOMAIN, FIRMWARE_PATH, FIRMWARE_TTL

_LOGGER = logging.getLogger(__name__)

DATA_FIRMWARE = "firmware"


@dataclass
class _Offer:
    sha256: str
    expires: float


class FirmwareServer:
    """Images by SHA-256, reachable through tokens that expire (one per install)."""

    def __init__(self) -> None:
        self._images: dict[str, bytes] = {}
        self._offers: dict[str, _Offer] = {}
        self.downloads = 0

    def offer(self, image: bytes, sha256: str, ttl: float = FIRMWARE_TTL) -> str:
        """Serve ``image`` for ``ttl`` seconds; returns the token of the URL."""
        self._expire()
        self._images[sha256] = image
        token = secrets.token_urlsafe(32)
        self._offers[token] = _Offer(sha256, time.monotonic() + ttl)
        return token

    def withdraw(self, token: str) -> None:
        self._offers.pop(token, None)
        self._expire()

    def get(self, token: str) -> bytes | None:
        self._expire()
        offer = self._offers.get(token)
        return self._images.get(offer.sha256) if offer else None

    def _expire(self) -> None:
        now = time.monotonic()
        for token in [t for t, o in self._offers.items() if o.expires < now]:
            del self._offers[token]
        used = {o.sha256 for o in self._offers.values()}
        for sha in [s for s in self._images if s not in used]:
            del self._images[sha]


class WbSmarthomeFirmwareView(HomeAssistantView):
    """The image for Sys.Update. No login: the token in the URL is the authorisation."""

    url = FIRMWARE_PATH
    name = "api:wb_smarthome:firmware"
    requires_auth = False

    def __init__(self, server: FirmwareServer) -> None:
        self._server = server

    async def get(self, request: web.Request, token: str) -> web.StreamResponse:
        image = self._server.get(token)
        if image is None:
            return web.Response(status=404)
        self._server.downloads += 1
        _LOGGER.debug("Firmware download by %s (%d bytes)", request.remote, len(image))
        return web.Response(body=image, content_type="application/octet-stream",
                            headers={"Cache-Control": "no-store"})


@callback
def async_get_firmware_server(hass: HomeAssistant) -> FirmwareServer:
    """The firmware server of this Home Assistant instance, registered on first use."""
    data = hass.data.setdefault(DOMAIN, {})
    server = data.get(DATA_FIRMWARE)
    if server is None:
        server = data[DATA_FIRMWARE] = FirmwareServer()
        hass.http.register_view(WbSmarthomeFirmwareView(server))
    return server


def firmware_url(hass: HomeAssistant, token: str) -> str | None:
    """URL of an offered image in the local network, None if Home Assistant has no internal URL."""
    try:
        base = get_url(hass, allow_external=False, allow_cloud=False, prefer_external=False)
    except NoURLAvailableError:
        return None
    if base.startswith("https://"):
        _LOGGER.warning(
            "Devices download firmware from %s: they must trust its certificate. "
            "Prefer an http:// internal URL in the local network", base,
        )
    return base.rstrip("/") + FIRMWARE_PATH.replace("{token}", token)
