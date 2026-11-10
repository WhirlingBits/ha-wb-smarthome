"""Exceptions of the WB Smarthome client."""

from __future__ import annotations


class WbSmarthomeError(Exception):
    """Base class of all errors."""


class CannotConnect(WbSmarthomeError):
    """The device is not reachable or closed the connection."""


class InvalidAuth(WbSmarthomeError):
    """The token is missing or wrong."""


class UnsupportedApiVersion(WbSmarthomeError):
    """The device speaks a newer major version of the protocol."""

    def __init__(self, version: int) -> None:
        super().__init__(f"Unsupported API version {version}")
        self.version = version


class RpcError(WbSmarthomeError):
    """The device answered with a JSON-RPC error."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"{message} ({code})")
        self.code = code
        self.message = message
