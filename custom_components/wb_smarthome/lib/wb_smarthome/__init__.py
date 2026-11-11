"""Async client for the WB Smarthome local API of Whirlingbits devices."""

from .const import API_VERSION, DEFAULT_PORT, MDNS_SERVICE_TYPE
from .device import WbSmarthomeDevice, fetch_info
from .hub import WbSmarthomeHub, generate_token
from .exceptions import CannotConnect, InvalidAuth, RpcError, UnsupportedApiVersion, WbSmarthomeError
from .models import Channel, Command, DeviceInfo, Entity

__all__ = [
    "API_VERSION",
    "DEFAULT_PORT",
    "MDNS_SERVICE_TYPE",
    "CannotConnect",
    "Channel",
    "Command",
    "DeviceInfo",
    "Entity",
    "InvalidAuth",
    "RpcError",
    "UnsupportedApiVersion",
    "WbSmarthomeDevice",
    "WbSmarthomeError",
    "WbSmarthomeHub",
    "generate_token",
    "fetch_info",
]

__version__ = "0.2.0"
