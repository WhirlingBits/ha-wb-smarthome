"""Config flow of the WB Smarthome integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from .lib.wb_smarthome import (
    API_VERSION,
    CannotConnect,
    DeviceInfo,
    InvalidAuth,
    UnsupportedApiVersion,
    WbSmarthomeDevice,
    WbSmarthomeError,
    generate_token,
)

from . import device_store
from .const import CONF_HUB_TOKEN, DEFAULT_PORT, DOMAIN
from .hub_support import async_configure_hub

_LOGGER = logging.getLogger(__name__)


class WbSmarthomeConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a device manually or after mDNS discovery."""

    VERSION = 1

    def __init__(self) -> None:
        self._host: str | None = None
        self._port: int = DEFAULT_PORT
        self._name: str | None = None
        self._hub_token: str | None = None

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
    # Manual
    # ------------------------------------------------------------------
    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host, port = user_input[CONF_HOST].strip(), user_input[CONF_PORT]
            token = user_input.get(CONF_TOKEN) or None
            info = await self._async_try(host, port, token, errors)
            if info is not None:
                await self.async_set_unique_id(info.id)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port})
                return self._create(info, host, port, token)
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=(user_input or {}).get(CONF_HOST, "")): str,
                vol.Required(CONF_PORT, default=(user_input or {}).get(CONF_PORT, DEFAULT_PORT)): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=65535)
                ),
                vol.Optional(CONF_TOKEN): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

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
