"""Fixtures: Home Assistant test harness plus the device simulator of wb-smarthome."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from wb_smarthome.simulator import Simulator

from custom_components.wb_smarthome.const import DOMAIN

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def no_mdns_search():
    """The user flow searches the network with mDNS: not in tests (see the fixture discovered)."""
    with patch("custom_components.wb_smarthome.config_flow.async_discover_devices", AsyncMock(return_value=[])):
        yield


@pytest.fixture
async def simulator(socket_enabled):
    """A simulated device on 127.0.0.1 (real HTTP / WebSocket)."""
    sim = Simulator()
    await sim.start("127.0.0.1", 0)
    yield sim
    await sim.stop()


async def setup_entry(hass: HomeAssistant, sim: Simulator, token: str | None = None) -> MockConfigEntry:
    data = {CONF_HOST: "127.0.0.1", CONF_PORT: sim.port}
    if token:
        data[CONF_TOKEN] = token
    entry = MockConfigEntry(domain=DOMAIN, unique_id=sim.info["id"], title=sim.info["name"], data=data)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def wait_for(predicate, timeout: float = 3.0) -> None:
    """Notifications arrive over a real socket: poll until they were applied."""
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)
