"""Config flow of the WB Smarthome integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigEntryState, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    ObjectSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from .lib.wb_smarthome import (
    API_VERSION,
    RpcError,
    CannotConnect,
    DeviceInfo,
    FirmwareError,
    InvalidAuth,
    UnsupportedApiVersion,
    WbSmarthomeDevice,
    WbSmarthomeError,
    fetch_manifest,
    generate_token,
)

from . import device_store
from .const import CONF_FIRMWARE_HEADER, CONF_FIRMWARE_URL, CONF_HUB_TOKEN, DEFAULT_PORT, DOMAIN
from .discovery import DiscoveredDevice, async_discover_devices
from .display_sync import DisplaySync, check_config, generate_layout, get_display_sync, normalize_layout
from .lib.wb_smarthome.display import SOURCE_HOMEASSISTANT, LayoutError, iter_widgets, source_refs
from .hub_support import async_configure_hub

_LOGGER = logging.getLogger(__name__)

CONF_DEVICE = "device"
MANUAL = "manual"


def split_host_port(text: str) -> tuple[str, int] | None:
    """"host", "host:port", "[ipv6]:port" or a bare IPv6 address; None if invalid."""
    text = text.strip().removeprefix("http://").removeprefix("ws://").rstrip("/")
    host, port = text, DEFAULT_PORT
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return None
        host, rest = text[1:end], text[end + 1 :]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return None
            port = int(rest[1:])
    elif text.count(":") == 1:
        host, _, port_text = text.partition(":")
        if not port_text.isdigit():
            return None
        port = int(port_text)
    if not host or not 1 <= port <= 65535 or any(c.isspace() for c in host):
        return None
    return host, port


class WbSmarthomeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a device manually or after mDNS discovery."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return WbSmarthomeOptionsFlow()

    def __init__(self) -> None:
        self._host: str | None = None
        self._port: int = DEFAULT_PORT
        self._name: str | None = None
        self._hub_token: str | None = None
        self._discovered: list[DiscoveredDevice] = []

    async def _async_validate(self, host: str, port: int, token: str | None) -> DeviceInfo:
        """Connect once. A sleeping device is awake now (setup): configure its hub connection and
        keep its description, Home Assistant cannot ask it again while it sleeps."""
        device = WbSmarthomeDevice(host, port, token, session=async_get_clientsession(self.hass))
        device.auto_sleep = False
        try:
            await device.connect(reconnect=False)
            info = device.info
            assert info is not None
            if info.sleeping:
                self._hub_token = self._hub_token or generate_token()
                await async_configure_hub(self.hass, device, self._hub_token)
                await device_store(self.hass, info.id).async_save(device.snapshot())
                try:
                    await device.sleep()
                except WbSmarthomeError:
                    pass
            return info
        finally:
            await device.disconnect()

    async def _async_try(
        self, host: str, port: int, token: str | None, errors: dict[str, str]
    ) -> DeviceInfo | None:
        try:
            return await self._async_validate(host, port, token)
        except InvalidAuth:
            errors["base"] = "invalid_auth"
        except UnsupportedApiVersion:
            errors["base"] = "unsupported_api"
        except CannotConnect:
            errors["base"] = "cannot_connect"
        except WbSmarthomeError:
            _LOGGER.exception("Unexpected error talking to %s", host)
            errors["base"] = "unknown"
        return None

    def _create(self, info: DeviceInfo, host: str, port: int, token: str | None) -> ConfigFlowResult:
        data = {CONF_HOST: host, CONF_PORT: port}
        if token:
            data[CONF_TOKEN] = token
        if info.sleeping and self._hub_token:
            data[CONF_HUB_TOKEN] = self._hub_token
        return self.async_create_entry(title=info.name, data=data)

    # ------------------------------------------------------------------
    # Started by the user: pick a device found with mDNS, or enter its address
    # ------------------------------------------------------------------
    async def _async_discover(self) -> list[DiscoveredDevice]:
        configured = self._async_current_ids(include_ignore=False)
        return [d for d in await async_discover_devices(self.hass) if d.id not in configured]

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        self._discovered = await self._async_discover()
        if not self._discovered:
            return await self.async_step_manual()
        return await self.async_step_pick()

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            choice = user_input[CONF_DEVICE]
            device = next((d for d in self._discovered if d.id == choice), None)
            if device is None:
                return await self.async_step_manual()
            self._host, self._port, self._name = device.host, device.port, device.name
            await self.async_set_unique_id(device.id, raise_on_progress=False)
            self._abort_if_unique_id_configured(updates={CONF_HOST: device.host, CONF_PORT: device.port})
            if device.auth:
                return await self.async_step_auth()
            info = await self._async_try(device.host, device.port, None, errors)
            if info is not None:
                return self._create(info, device.host, device.port, None)
            if errors.get("base") == "invalid_auth":
                return await self.async_step_auth()
        options = [SelectOptionDict(value=d.id, label=f"{d.name} ({d.host})") for d in self._discovered]
        options.append(SelectOptionDict(value=MANUAL, label=MANUAL))
        schema = vol.Schema(
            {
                vol.Required(CONF_DEVICE, default=self._discovered[0].id): SelectSelector(
                    SelectSelectorConfig(options=options, translation_key=CONF_DEVICE)
                )
            }
        )
        return self.async_show_form(step_id="pick", data_schema=schema, errors=errors)

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Only the address: port 80 unless given as host:port, a token only if the device asks."""
        errors: dict[str, str] = {}
        if user_input is not None:
            address = split_host_port(user_input[CONF_HOST])
            if address is None:
                errors[CONF_HOST] = "invalid_host"
            else:
                host, port = address
                info = await self._async_try(host, port, None, errors)
                if info is not None:
                    await self.async_set_unique_id(info.id, raise_on_progress=False)
                    self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port})
                    return self._create(info, host, port, None)
                if errors.get("base") == "invalid_auth":
                    self._host, self._port = host, port
                    return await self.async_step_auth()
        schema = vol.Schema({vol.Required(CONF_HOST, default=(user_input or {}).get(CONF_HOST, "")): str})
        return self.async_show_form(step_id="manual", data_schema=schema, errors=errors)

    # ------------------------------------------------------------------
    # mDNS
    # ------------------------------------------------------------------
    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        props = discovery_info.properties
        device_id = props.get("id")
        if not device_id:
            return self.async_abort(reason="not_wb_device")
        try:
            api = int(props.get("api", API_VERSION))
        except ValueError:
            api = API_VERSION
        if api > API_VERSION:
            return self.async_abort(reason="unsupported_api")

        self._host = discovery_info.host
        self._port = discovery_info.port or DEFAULT_PORT
        # A known device announced itself: it is awake (sleeping devices: only now reachable)
        known = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, device_id)
        if known is not None and known.state is ConfigEntryState.LOADED:
            self.hass.async_create_task(known.runtime_data.wake_hint(self._host, self._port))
        await self.async_set_unique_id(device_id)
        # Known device with a new address: update it and finish
        self._abort_if_unique_id_configured(updates={CONF_HOST: self._host, CONF_PORT: self._port})

        self._name = discovery_info.name.removesuffix("." + discovery_info.type).replace("\\032", " ")
        self.context["title_placeholders"] = {"name": self._name}
        if props.get("auth") == "1":
            return await self.async_step_auth()
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._host is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            info = await self._async_try(self._host, self._port, None, errors)
            if info is not None:
                return self._create(info, self._host, self._port, None)
            if errors.get("base") == "invalid_auth":
                return await self.async_step_auth()
        self._set_confirm_only()
        return self.async_show_form(
            step_id="confirm",
            description_placeholders={"name": self._name or self._host, "host": self._host},
            errors=errors,
        )

    async def async_step_auth(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._host is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN]
            info = await self._async_try(self._host, self._port, token, errors)
            if info is not None:
                if self.unique_id is None:  # address entered by the user
                    await self.async_set_unique_id(info.id, raise_on_progress=False)
                    self._abort_if_unique_id_configured(updates={CONF_HOST: self._host, CONF_PORT: self._port})
                return self._create(info, self._host, self._port, token)
        return self.async_show_form(
            step_id="auth",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): str}),
            description_placeholders={"name": self._name or self._host},
            errors=errors,
        )

    # ------------------------------------------------------------------
    # Token changed on the device
    # ------------------------------------------------------------------
    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_TOKEN]
            info = await self._async_try(entry.data[CONF_HOST], entry.data[CONF_PORT], token, errors)
            if info is not None:
                await self.async_set_unique_id(info.id)
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                updates = {CONF_TOKEN: token}
                if self._hub_token:
                    updates[CONF_HUB_TOKEN] = self._hub_token
                return self.async_update_reload_and_abort(entry, data_updates=updates)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): str}),
            description_placeholders={"name": entry.title},
            errors=errors,
        )


class WbSmarthomeOptionsFlow(OptionsFlow):
    """Configure: the connection of Home Assistant and the settings of the device.

    Device settings go to the device with Sys.SetConfig (they take effect after a
    restart). A sleeping device gets them at its next wake-up.
    """

    def __init__(self) -> None:
        self._device_config: dict[str, Any] | None = None

    @property
    def _device(self) -> WbSmarthomeDevice | None:
        entry = self.config_entry
        return getattr(entry, "runtime_data", None) if entry.state is ConfigEntryState.LOADED else None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = ["device", "firmware", "connection"]
        if self._display_info() is not None:
            options.insert(0, "display")
        return self.async_show_menu(step_id="init", menu_options=options)

    # ------------------------------------------------------------------
    # Display (Tegulo): the layout is stored on the device, see display_sync.py
    # ------------------------------------------------------------------
    def _display_sync(self) -> DisplaySync | None:
        return get_display_sync(self.hass, self.config_entry.entry_id) if self._device else None

    def _display_info(self) -> dict[str, Any] | None:
        sync = self._display_sync()
        return sync.info if sync else None

    async def _write_display(self, layout: Any, errors: dict[str, str], placeholders: dict[str, str]) -> bool:
        """Store @layout on the device; False with errors filled in when that failed."""
        sync = self._display_sync()
        if sync is None:
            errors["base"] = "cannot_connect"
            return False
        try:
            normalize_layout(layout)
            check_config(self.hass, layout, sync.info)
            await sync.async_write_layout(layout)
        except LayoutError as err:
            errors["base"] = "invalid_layout"
            placeholders["error"] = str(err)
        except RpcError as err:
            errors["base"] = "invalid_layout"
            placeholders["error"] = err.message
        except WbSmarthomeError:
            errors["base"] = "cannot_connect"
        return not errors

    async def async_step_display(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="display", menu_options=["display_entities", "display_layout"])

    async def async_step_display_entities(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Quick setup: a clock and one widget per entity (light, thermostat, cover, ...), in pages of 4 x 3."""
        sync = self._display_sync()
        current = (sync.layout if sync else None) or {}
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            entities = user_input.get("entities") or []
            title = (user_input.get("title") or self.config_entry.title).strip()
            try:
                layout = generate_layout(self.hass, entities, title, user_input.get("clock", True))
            except LayoutError as err:
                errors["base"] = "invalid_layout"
                placeholders["error"] = str(err)
            else:
                if await self._write_display(layout, errors, placeholders):
                    return self.async_create_entry(data=dict(self.config_entry.options))
        pages = current.get("pages") or [{}]
        bound = [e for w in iter_widgets(current) if (e := source_refs(w, SOURCE_HOMEASSISTANT)[0])]
        has_clock = any(w.get("type") == "clock" for w in iter_widgets(current)) or not current
        schema = vol.Schema(
            {
                vol.Optional("title", description={"suggested_value": pages[0].get("title") or self.config_entry.title}): str,
                vol.Optional("clock", default=has_clock): BooleanSelector(),
                vol.Optional("entities", description={"suggested_value": bound}): EntitySelector(
                    EntitySelectorConfig(multiple=True)
                ),
            }
        )
        return self.async_show_form(
            step_id="display_entities", data_schema=schema, errors=errors, description_placeholders=placeholders
        )

    async def async_step_display_layout(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The layout stored on the device as YAML: pages, grid, positions, actions and the sources."""
        sync = self._display_sync()
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            layout = user_input.get("layout")
            if not layout:
                return self.async_create_entry(data=dict(self.config_entry.options))  # nothing changed
            if await self._write_display(layout, errors, placeholders):
                return self.async_create_entry(data=dict(self.config_entry.options))
        current = sync.layout if sync else None
        suggested = current or generate_layout(self.hass, [], self.config_entry.title, True)
        suggested = {k: v for k, v in suggested.items() if k != "version"}
        schema = vol.Schema({vol.Optional("layout", description={"suggested_value": suggested}): ObjectSelector()})
        return self.async_show_form(
            step_id="display_layout", data_schema=schema, errors=errors, description_placeholders=placeholders
        )

    # ------------------------------------------------------------------
    async def async_step_firmware(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manifest of the firmware updates (protocol section 14) and optional credentials of the registry."""
        options = dict(self.config_entry.options)
        errors: dict[str, str] = {}
        placeholders = {"error": ""}
        if user_input is not None:
            url = (user_input.get(CONF_FIRMWARE_URL) or "").strip()
            header = (user_input.get(CONF_FIRMWARE_HEADER) or "").strip()
            if not url:
                options.pop(CONF_FIRMWARE_URL, None)
                options.pop(CONF_FIRMWARE_HEADER, None)
                return self.async_create_entry(data=options)
            try:
                manifest = await fetch_manifest(async_get_clientsession(self.hass), url, header or None)
            except FirmwareError as err:
                errors["base"] = "firmware_manifest"
                placeholders["error"] = str(err)
            else:
                device = self._device
                model = device.info.model if device and device.info else None
                if model is not None and not manifest.matches(model):
                    errors["base"] = "firmware_model"
                    placeholders["error"] = f"{manifest.model} ≠ {model}"
            if not errors:
                options[CONF_FIRMWARE_URL] = url
                if header:
                    options[CONF_FIRMWARE_HEADER] = header
                else:
                    options.pop(CONF_FIRMWARE_HEADER, None)
                return self.async_create_entry(data=options)
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_FIRMWARE_URL, description={"suggested_value": options.get(CONF_FIRMWARE_URL, "")}
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
                vol.Optional(
                    CONF_FIRMWARE_HEADER, description={"suggested_value": options.get(CONF_FIRMWARE_HEADER, "")}
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            }
        )
        return self.async_show_form(
            step_id="firmware", data_schema=schema, errors=errors, description_placeholders=placeholders
        )

    # ------------------------------------------------------------------
    async def async_step_connection(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        errors: dict[str, str] = {}
        if user_input is not None:
            host, port = user_input[CONF_HOST].strip(), user_input[CONF_PORT]
            token = user_input.get(CONF_TOKEN) or None
            sleeping = self._device is not None and self._device.sleeping_device and not self._device.connected
            if not sleeping:
                device = WbSmarthomeDevice(host, port, token, session=async_get_clientsession(self.hass))
                device.auto_sleep = False
                try:
                    await device.connect(reconnect=False)
                    if device.info and device.info.id != entry.unique_id:
                        errors["base"] = "wrong_device"
                except InvalidAuth:
                    errors["base"] = "invalid_auth"
                except WbSmarthomeError:
                    errors["base"] = "cannot_connect"
                finally:
                    await device.disconnect()
            if not errors:
                data = {**entry.data, CONF_HOST: host, CONF_PORT: port}
                data.pop(CONF_TOKEN, None)
                if token:
                    data[CONF_TOKEN] = token
                self.hass.config_entries.async_update_entry(entry, data=data)
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_create_entry(data=dict(entry.options))
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=entry.data[CONF_HOST]): str,
                vol.Required(CONF_PORT, default=entry.data[CONF_PORT]): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                vol.Optional(CONF_TOKEN, description={"suggested_value": entry.data.get(CONF_TOKEN, "")}): str,
            }
        )
        return self.async_show_form(step_id="connection", data_schema=schema, errors=errors)

    # ------------------------------------------------------------------
    async def async_step_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        device = self._device
        if device is None or device.info is None:
            return self.async_abort(reason="not_loaded")
        errors: dict[str, str] = {}
        awake = device.connected

        if self._device_config is None and awake:
            try:
                self._device_config = await device.get_config()
            except RpcError:
                return self.async_abort(reason="no_device_settings")
            except WbSmarthomeError:
                awake = False
        current = self._device_config or {}
        mqtt_available = bool(current.get("mqtt", {}).get("available"))

        if user_input is not None:
            params = self._changed_settings(user_input, current, mqtt_available)
            restart = user_input.get("restart", True)
            if params or restart:
                try:
                    if device.connected:
                        if params:
                            await device.set_config(**params)
                        if restart:
                            await device.reboot()
                    else:
                        if params:
                            device.queue_call("Sys.SetConfig", params)
                        if restart:
                            device.queue_call("Sys.Reboot")
                except RpcError as err:
                    _LOGGER.warning("Settings rejected by %s: %s", device.host, err)
                    errors["base"] = "invalid_settings"
                except WbSmarthomeError:
                    errors["base"] = "cannot_connect"
            if not errors:
                if "api" in params:
                    # Keep access after the restart: Home Assistant uses the new token too
                    data = {**self.config_entry.data}
                    data.pop(CONF_TOKEN, None)
                    if params["api"]["token"]:
                        data[CONF_TOKEN] = params["api"]["token"]
                    self.hass.config_entries.async_update_entry(self.config_entry, data=data)
                return self.async_create_entry(data=dict(self.config_entry.options))

        fields: dict[Any, Any] = {
            vol.Optional("name", description={"suggested_value": current.get("name", device.info.name)}): str,
            vol.Optional("wifi_ssid", description={"suggested_value": current.get("wifi", {}).get("ssid", "")}): str,
            vol.Optional("wifi_password"): str,
        }
        if mqtt_available or not awake:
            m = current.get("mqtt", {})
            fields.update(
                {
                    vol.Optional("mqtt_uri", description={"suggested_value": m.get("uri", "")}): str,
                    vol.Optional("mqtt_port", description={"suggested_value": m.get("port", 0)}): vol.All(
                        vol.Coerce(int), vol.Range(min=0, max=65535)
                    ),
                    vol.Optional("mqtt_username", description={"suggested_value": m.get("username", "")}): str,
                    vol.Optional("mqtt_password"): str,
                    vol.Optional("mqtt_topic", description={"suggested_value": m.get("topic", "")}): str,
                }
            )
        fields.update(
            {
                vol.Optional("api_token"): str,
                vol.Optional("api_token_remove", default=False): bool,
                vol.Optional("restart", default=True): bool,
            }
        )
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={"name": device.info.name},
        )

    @staticmethod
    def _changed_settings(user_input: dict[str, Any], current: dict[str, Any], mqtt_available: bool) -> dict[str, Any]:
        params: dict[str, Any] = {}
        name = (user_input.get("name") or "").strip()
        if name and name != current.get("name"):
            params["name"] = name
        ssid = (user_input.get("wifi_ssid") or "").strip()
        wifi_password = user_input.get("wifi_password") or ""
        if ssid and (ssid != current.get("wifi", {}).get("ssid") or wifi_password):
            params["wifi"] = {"ssid": ssid}
            if wifi_password:
                params["wifi"]["password"] = wifi_password
        m = current.get("mqtt", {})
        mqtt_keys = ("mqtt_uri", "mqtt_port", "mqtt_username", "mqtt_topic")
        if any(k in user_input for k in mqtt_keys) and (mqtt_available or not current):
            new = {
                "uri": (user_input.get("mqtt_uri") or "").strip(),
                "port": int(user_input.get("mqtt_port") or 0),
                "username": user_input.get("mqtt_username") or "",
                "topic": (user_input.get("mqtt_topic") or "").strip(),
            }
            changed = (new["uri"] != m.get("uri", "") or new["port"] != m.get("port", 0)
                       or new["username"] != m.get("username", "") or new["topic"] != m.get("topic", ""))
            if new["uri"] and new["topic"] and (changed or user_input.get("mqtt_password")):
                params["mqtt"] = new
                if user_input.get("mqtt_password"):
                    params["mqtt"]["password"] = user_input["mqtt_password"]
        if user_input.get("api_token_remove"):
            params["api"] = {"token": ""}
        elif user_input.get("api_token"):
            params["api"] = {"token": user_input["api_token"]}
        return params
