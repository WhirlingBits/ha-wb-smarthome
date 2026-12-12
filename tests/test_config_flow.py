"""Config flow tests against the simulator."""

from __future__ import annotations

from ipaddress import ip_address
from unittest.mock import AsyncMock, patch

import pytest

from homeassistant import config_entries
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.wb_smarthome.config_flow import split_host_port
from custom_components.wb_smarthome.const import DOMAIN
from custom_components.wb_smarthome.discovery import DiscoveredDevice


def zeroconf_info(port: int, **props: str) -> ZeroconfServiceInfo:
    properties = {"id": "simulator_001", "model": "Simulator", "api": "1", "auth": "0", "sw": "0.1.0"}
    properties.update(props)
    return ZeroconfServiceInfo(
        ip_address=ip_address("127.0.0.1"),
        ip_addresses=[ip_address("127.0.0.1")],
        hostname="simulator-001.local.",
        name="Simulator 001._wb-smarthome._tcp.local.",
        port=port,
        type="_wb-smarthome._tcp.local.",
        properties=properties,
    )


@pytest.fixture
def discovered():
    """Result of the mDNS search of the user flow (no search on the test network)."""
    devices: list[DiscoveredDevice] = []
    with patch("custom_components.wb_smarthome.config_flow.async_discover_devices", AsyncMock(return_value=devices)):
        yield devices


def found(port: int, auth: bool = False) -> DiscoveredDevice:
    return DiscoveredDevice(id="simulator_001", name="Simulator 001", host="127.0.0.1", port=port, auth=auth)


async def test_user_flow(hass: HomeAssistant, simulator, discovered) -> None:
    """Nothing found: only the address is asked for."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "manual"
    assert list(result["data_schema"].schema) == [CONF_HOST]

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: f"127.0.0.1:{simulator.port}"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Simulator 001"
    assert result["data"] == {CONF_HOST: "127.0.0.1", CONF_PORT: simulator.port}
    assert result["result"].unique_id == "simulator_001"
    await hass.async_block_till_done()


async def test_user_flow_cannot_connect(hass: HomeAssistant, socket_enabled, discovered) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: "127.0.0.1:1"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_flow_invalid_address(hass: HomeAssistant, discovered) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: "host:port"})
    assert result["errors"] == {CONF_HOST: "invalid_host"}


async def test_user_flow_token(hass: HomeAssistant, simulator, discovered) -> None:
    """The token is asked for only because the device requires one."""
    simulator.token = "secret"
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: f"127.0.0.1:{simulator.port}"}
    )
    assert result["step_id"] == "auth"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: "wrong"})
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: "secret"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_TOKEN] == "secret"
    assert result["result"].unique_id == "simulator_001"
    await hass.async_block_till_done()


async def test_user_flow_pick_discovered(hass: HomeAssistant, simulator, discovered) -> None:
    """A device found with mDNS is added by choosing it, even while its discovery is pending."""
    discovered.append(found(simulator.port))
    pending = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf_info(simulator.port)
    )
    assert pending["step_id"] == "confirm"

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["step_id"] == "pick"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device": "simulator_001"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_HOST: "127.0.0.1", CONF_PORT: simulator.port}
    await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_user_flow_pick_needs_token(hass: HomeAssistant, simulator, discovered) -> None:
    simulator.token = "secret"
    discovered.append(found(simulator.port, auth=True))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device": "simulator_001"})
    assert result["step_id"] == "auth"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: "secret"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_user_flow_pick_manual(hass: HomeAssistant, discovered) -> None:
    discovered.append(found(80))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device": "manual"})
    assert result["step_id"] == "manual"


async def test_user_flow_hides_configured(hass: HomeAssistant, discovered) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id="simulator_001", data={CONF_HOST: "127.0.0.1", CONF_PORT: 80}).add_to_hass(hass)
    discovered.append(found(80))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["step_id"] == "manual"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("192.168.1.20", ("192.168.1.20", 80)),
        (" soundalyzer.local ", ("soundalyzer.local", 80)),
        ("192.168.1.20:8080", ("192.168.1.20", 8080)),
        ("http://192.168.1.20/", ("192.168.1.20", 80)),
        ("[fe80::1]:8080", ("fe80::1", 8080)),
        ("fe80::1", ("fe80::1", 80)),
        ("", None),
        ("host:0", None),
        ("host:abc", None),
        ("a b", None),
    ],
)
def test_split_host_port(text: str, expected) -> None:
    assert split_host_port(text) == expected


async def test_zeroconf_flow(hass: HomeAssistant, simulator) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf_info(simulator.port)
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"]["name"] == "Simulator 001"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_HOST: "127.0.0.1", CONF_PORT: simulator.port}
    await hass.async_block_till_done()


async def test_zeroconf_flow_with_token(hass: HomeAssistant, simulator) -> None:
    simulator.token = "secret"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf_info(simulator.port, auth="1")
    )
    assert result["step_id"] == "auth"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: "secret"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_zeroconf_updates_address_of_known_device(hass: HomeAssistant, socket_enabled) -> None:
    entry = MockConfigEntry(domain=DOMAIN, unique_id="simulator_001", data={CONF_HOST: "10.0.0.9", CONF_PORT: 80})
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf_info(8080)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data == {CONF_HOST: "127.0.0.1", CONF_PORT: 8080}


async def test_zeroconf_ignores_foreign_and_newer_devices(hass: HomeAssistant) -> None:
    info = zeroconf_info(80)
    info.properties.pop("id")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=info
    )
    assert result["reason"] == "not_wb_device"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_ZEROCONF}, data=zeroconf_info(80, api="2")
    )
    assert result["reason"] == "unsupported_api"


async def test_reauth(hass: HomeAssistant, simulator) -> None:
    simulator.token = "new"
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="simulator_001",
        data={CONF_HOST: "127.0.0.1", CONF_PORT: simulator.port, CONF_TOKEN: "old"},
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: "wrong"})
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_TOKEN: "new"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_TOKEN] == "new"
    await hass.async_block_till_done()
