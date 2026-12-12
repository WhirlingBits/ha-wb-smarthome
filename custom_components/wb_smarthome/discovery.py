"""Search the network for WB Smarthome devices (mDNS), for the setup started by the user.

Discovered devices also show up on their own (zeroconf matcher in manifest.json); this
search lets the user pick a device when they start the setup themselves.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging

from homeassistant.components import zeroconf as ha_zeroconf
from homeassistant.core import HomeAssistant
from zeroconf import IPVersion, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo

from .const import DEFAULT_PORT

_LOGGER = logging.getLogger(__name__)

SERVICE_TYPE = "_wb-smarthome._tcp.local."
BROWSE_SECONDS = 2.0
RESOLVE_MS = 1500


@dataclass(frozen=True)
class DiscoveredDevice:
    """A device that answered the mDNS search."""

    id: str
    name: str
    host: str
    port: int
    auth: bool


def service_name(name: str) -> str:
    """Instance name of an mDNS service name, as shown to the user."""
    return name.removesuffix("." + SERVICE_TYPE).replace("\\032", " ")


async def async_discover_devices(hass: HomeAssistant) -> list[DiscoveredDevice]:
    """Devices that are awake now. Errors mean no devices: the user can still enter an address."""
    try:
        aiozc = await ha_zeroconf.async_get_async_instance(hass)
        names: set[str] = set()

        def on_change(zeroconf: Zeroconf, service_type: str, name: str, state_change: ServiceStateChange) -> None:
            if state_change is not ServiceStateChange.Removed:
                names.add(name)

        browser = AsyncServiceBrowser(aiozc.zeroconf, [SERVICE_TYPE], handlers=[on_change])
        try:
            await asyncio.sleep(BROWSE_SECONDS)
        finally:
            await browser.async_cancel()

        async def resolve(name: str) -> DiscoveredDevice | None:
            info = AsyncServiceInfo(SERVICE_TYPE, name)
            if not await info.async_request(aiozc.zeroconf, RESOLVE_MS):
                return None
            props = {
                (k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
                for k, v in info.properties.items()
            }
            addresses = info.parsed_addresses(IPVersion.V4Only) or info.parsed_addresses()
            if not props.get("id") or not addresses:
                return None
            return DiscoveredDevice(
                id=props["id"],
                name=service_name(name),
                host=addresses[0],
                port=info.port or DEFAULT_PORT,
                auth=props.get("auth") == "1",
            )

        found = await asyncio.gather(*(resolve(n) for n in sorted(names)))
    except Exception:  # noqa: BLE001 - discovery is a convenience, never fail the setup
        _LOGGER.debug("mDNS search failed", exc_info=True)
        return []
    return [d for d in found if d is not None]
