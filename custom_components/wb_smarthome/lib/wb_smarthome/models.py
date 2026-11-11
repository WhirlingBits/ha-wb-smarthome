"""Data model of the WB Smarthome local API."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    """Result of Device.GetInfo / GET /info."""

    id: str
    name: str
    model: str
    serial: str
    mac: str
    api: int
    manufacturer: str | None = None
    sw_version: str | None = None
    hw_version: str | None = None
    configuration_url: str | None = None
    auth: bool | None = None  # only in GET /info
    sleep: int = 0  # wake-up period of a sleeping (battery) device in seconds, 0: always on
    entities_hash: str | None = None

    @property
    def sleeping(self) -> bool:
        """True for devices that sleep between wake-ups (protocol section 13)."""
        return self.sleep > 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DeviceInfo:
        return cls(
            id=data["id"],
            name=data.get("name", data["id"]),
            model=data.get("model", ""),
            serial=data.get("serial", ""),
            mac=data.get("mac", ""),
            api=int(data.get("api", 0)),
            manufacturer=data.get("manufacturer"),
            sw_version=data.get("sw_version"),
            hw_version=data.get("hw_version"),
            configuration_url=data.get("configuration_url"),
            auth=data.get("auth"),
            sleep=int(data.get("sleep") or 0),
            entities_hash=data.get("entities_hash"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in (
            ("id", self.id), ("name", self.name), ("model", self.model), ("serial", self.serial),
            ("mac", self.mac), ("api", self.api), ("manufacturer", self.manufacturer),
            ("sw_version", self.sw_version), ("hw_version", self.hw_version),
            ("configuration_url", self.configuration_url), ("sleep", self.sleep),
            ("entities_hash", self.entities_hash),
        ) if v is not None}


@dataclass(frozen=True, slots=True)
class Command:
    """Accepted values of a command."""

    kind: str
    values: tuple[str, ...] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Command | None:
        if data is None:
            return None
        values = data.get("values")
        return cls(kind=data["kind"], values=tuple(values) if values is not None else None)


@dataclass(frozen=True, slots=True)
class Channel:
    """Named sub value of an entity (e.g. "temperature" of a climate entity)."""

    name: str
    state: bool
    command: Command | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Channel:
        return cls(
            name=data["name"],
            state=bool(data.get("state", False)),
            command=Command.from_dict(data.get("command")),
        )


@dataclass(frozen=True, slots=True)
class Entity:
    """One entity of a device (Device.GetEntities)."""

    id: str
    type: str
    name: str | None
    state: bool
    command: Command | None
    channels: dict[str, Channel] = field(default_factory=dict)
    attrs: dict[str, Any] = field(default_factory=dict)
    device_class: str | None = None
    unit: str | None = None
    state_class: str | None = None
    entity_category: str | None = None
    icon: str | None = None
    disabled_by_default: bool = False
    min: float | None = None
    max: float | None = None
    step: float | None = None
    options: tuple[str, ...] | None = None
    trigger_type: str | None = None
    trigger_subtype: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Entity:
        options = data.get("options")
        return cls(
            id=data["id"],
            type=data["type"],
            name=data.get("name"),
            state=bool(data.get("state", False)),
            command=Command.from_dict(data.get("command")),
            channels={c["name"]: Channel.from_dict(c) for c in data.get("channels", [])},
            attrs=dict(data.get("attrs", {})),
            device_class=data.get("device_class"),
            unit=data.get("unit"),
            state_class=data.get("state_class"),
            entity_category=data.get("entity_category"),
            icon=data.get("icon"),
            disabled_by_default=bool(data.get("disabled_by_default", False)),
            min=data.get("min"),
            max=data.get("max"),
            step=data.get("step"),
            options=tuple(options) if options is not None else None,
            trigger_type=data.get("trigger_type"),
            trigger_subtype=data.get("trigger_subtype"),
        )

    def has_channel(self, name: str) -> bool:
        return name in self.channels

    def channel_command(self, name: str) -> Command | None:
        channel = self.channels.get(name)
        return channel.command if channel is not None else None
