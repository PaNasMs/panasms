"""Load the custom component in Home Assistant with a simulated NAS."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from homeassistant import bootstrap, config_entries, loader
from homeassistant.core import HomeAssistant

from custom_components.panasms import api


class TestResolver(aiohttp.ThreadedResolver):
    """Keep local test startup independent of the host's network adapters."""

    __test__ = False

    async def real_close(self):
        await self.close()


@pytest.mark.asyncio
async def test_entry_lifecycle(tmp_path):
    (tmp_path / "custom_components").symlink_to(Path(api.__file__).resolve().parents[1])
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    await loader.async_get_custom_components(hass)
    await bootstrap.async_load_base_functionality(hass)
    snapshot = api.Snapshot.parse(
        {
            "id": "1" * 64,
            "version": 1,
            "name": "Example NAS",
            "stale": False,
            "scopes": ["monitor", "cooling"],
            "observedAt": 10,
            "sensors": {"cpu": 22.5, "storageFree": 3456},
        }
    )
    disconnected = asyncio.Event()

    async def events(self):
        try:
            yield snapshot
            await asyncio.Event().wait()
        finally:
            disconnected.set()

    try:
        with (
            patch(
                "homeassistant.helpers.aiohttp_client._async_make_resolver",
                return_value=TestResolver(),
            ),
            patch.object(api.Client, "events", events),
            patch.object(api.Client, "state", AsyncMock(return_value=snapshot)),
        ):
            flow = await hass.config_entries.flow.async_init(
                "panasms", context={"source": "user"}
            )
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"],
                {"host": "example.local", "pairing_code": "1" * 64 + "." + "2" * 64},
            )
            assert result["type"] == "create_entry"
            await hass.async_block_till_done()
            entry = hass.config_entries.async_entries("panasms")[0]
            assert entry.state == config_entries.ConfigEntryState.LOADED
            assert len(hass.states.async_all("button")) == 3
            assert len(hass.states.async_all("sensor")) == 14
            assert hass.states.get("sensor.example_nas_cpu_usage").state == "22.5"
            assert (
                hass.states.get("sensor.example_nas_memory_usage").state
                == "unavailable"
            )
            assert await hass.config_entries.async_unload(entry.entry_id)
            await asyncio.wait_for(disconnected.wait(), 2)
            assert all(
                entity.state == "unavailable" for entity in hass.states.async_all()
            )
    finally:
        await hass.async_stop(force=True)
