"""Hub side of the device connection (protocol section 13.2).

Devices connect to the hub with a WebSocket, send ``NotifyWake`` and then answer
requests like on the local API. The hub maps the connection to the registered
:class:`~wb_smarthome.device.WbSmarthomeDevice` by the device id and checks the
token it issued for that device::

    hub = WbSmarthomeHub()
    token = hub.register(device)               # after the device's info is known
    await device.set_hub("ws://192.168.1.10:8123/api/wb_smarthome/ws", token)
    app.router.add_get("/api/wb_smarthome/ws", hub.handle)
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
from collections.abc import Callable
from typing import Any

from aiohttp import WSMsgType, web

from .const import NOTIFY_WAKE
from .device import WbSmarthomeDevice

_LOGGER = logging.getLogger(__name__)

WAKE_TIMEOUT = 5.0
HUB_TOKEN_HEADER = "X-WB-Hub-Token"

UnknownDeviceCallback = Callable[[dict[str, Any], str | None], None]
"""(NotifyWake params, remote address) of a device that is not registered"""


def generate_token() -> str:
    return secrets.token_urlsafe(24)


class WbSmarthomeHub:
    """Accepts the connections of devices (aiohttp handler :meth:`handle`)."""

    def __init__(self) -> None:
        self._devices: dict[str, tuple[WbSmarthomeDevice, str | None]] = {}
        self._unknown_cbs: list[UnknownDeviceCallback] = []

    def register(self, device: WbSmarthomeDevice, token: str | None = None, device_id: str | None = None) -> str | None:
        """Accept connections of ``device``. Returns the token it must send (generated if not given).

        ``token=""`` accepts the device without a token (not recommended).
        """
        device_id = device_id or (device.info.id if device.info else None)
        if not device_id:
            raise ValueError("device id unknown: connect once or pass device_id")
        if token is None:
            token = generate_token()
        self._devices[device_id] = (device, token or None)
        return token

    def unregister(self, device_id: str) -> None:
        self._devices.pop(device_id, None)

    def device(self, device_id: str) -> WbSmarthomeDevice | None:
        entry = self._devices.get(device_id)
        return entry[0] if entry else None

    def subscribe_unknown(self, cb: UnknownDeviceCallback) -> Callable[[], None]:
        """Called when a device that is not registered connects (e.g. to offer its setup)."""
        self._unknown_cbs.append(cb)
        return lambda: self._unknown_cbs.remove(cb) if cb in self._unknown_cbs else None

    async def handle(self, request: web.Request) -> web.StreamResponse:
        """aiohttp handler for the hub endpoint (GET, WebSocket upgrade)."""
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        remote = request.remote
        try:
            msg = await ws.receive(timeout=WAKE_TIMEOUT)
        except TimeoutError:
            _LOGGER.debug("No NotifyWake from %s", remote)
            await ws.close()
            return ws
        wake = self._parse_wake(msg)
        if wake is None:
            _LOGGER.debug("First message from %s is not NotifyWake", remote)
            await ws.close()
            return ws

        device_id = wake.get("id")
        entry = self._devices.get(device_id) if isinstance(device_id, str) else None
        if entry is None:
            _LOGGER.info("Unknown device %s connected from %s", device_id, remote)
            for cb in list(self._unknown_cbs):
                try:
                    cb(wake, remote)
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Error in callback %s", cb)
            await ws.close()
            return ws

        device, token = entry
        if token is not None:
            header = request.headers.get(HUB_TOKEN_HEADER, "")
            if not hmac.compare_digest(header, token):
                _LOGGER.warning("Device %s from %s sent a wrong token", device_id, remote)
                await ws.close()
                return ws

        # Sleeping devices are only reached this way: follow a new address (DHCP). Not for always-on
        # devices, whose connection could come through a router (NAT) while Home Assistant reaches them directly.
        if remote and remote not in ("127.0.0.1", "::1") and remote != device.host and device.sleeping_device:
            device.host = remote
        await device.run_attached(ws, wake)
        return ws

    @staticmethod
    def _parse_wake(msg: Any) -> dict[str, Any] | None:
        if msg.type != WSMsgType.TEXT:
            return None
        try:
            data = json.loads(msg.data)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict) or data.get("method") != NOTIFY_WAKE or not isinstance(data.get("params"), dict):
            return None
        return data["params"]


async def run_standalone_hub(hub: WbSmarthomeHub, host: str = "0.0.0.0", port: int = 0, path: str = "/ws") -> tuple[web.AppRunner, int]:
    """Serve ``hub`` on its own aiohttp server (tests, tools). Returns the runner and the port."""
    app = web.Application()
    app.router.add_get(path, hub.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    server = site._server  # noqa: SLF001
    bound = server.sockets[0].getsockname()[1] if server and server.sockets else port
    await asyncio.sleep(0)
    return runner, bound
