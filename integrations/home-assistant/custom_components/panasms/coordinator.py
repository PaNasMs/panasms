"""Monitor a single PaNasMs device without polling its storage."""

import asyncio
import logging
from contextlib import aclosing

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    AUTH_ERRORS,
    COMMANDS,
    DOMAIN,
    PAIRING,
    TRANSPORT_ERRORS,
    Client,
    CommandRejected,
    Snapshot,
    reject_redirects,
)

_LOGGER = logging.getLogger(__name__)


def session(hass: HomeAssistant, *, auto_cleanup: bool = True) -> aiohttp.ClientSession:
    return async_create_clientsession(
        hass,
        auto_cleanup=auto_cleanup,
        middlewares=(reject_redirects,),
        cookie_jar=aiohttp.DummyCookieJar(),
    )


class Coordinator(DataUpdateCoordinator[Snapshot]):
    """Fetch a fresh snapshot at setup and on each reconnection."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry)
        self.api = Client(
            session(hass), entry.data[CONF_HOST], entry.data[PAIRING], entry.unique_id
        )
        self.revoked = False

    async def _async_update_data(self) -> Snapshot:
        try:
            return await self.api.state()
        except AUTH_ERRORS:
            raise ConfigEntryAuthFailed from None
        except TRANSPORT_ERRORS:
            raise UpdateFailed("NAS unavailable") from None

    def revoke(self) -> None:
        if not self.revoked:
            self.revoked = True
            self.async_set_update_error(ConfigEntryAuthFailed("Pairing rejected"))
            self.config_entry.async_start_reauth(self.hass)

    async def listen(self) -> None:
        delay = 1
        reconnect = False
        while not self.revoked:
            try:
                if reconnect:
                    self.async_set_updated_data(await self.api.state())
                async with aclosing(self.api.events()) as events:
                    async for snapshot in events:
                        if self.revoked:
                            return
                        self.async_set_updated_data(snapshot)
                        delay = 1
            except AUTH_ERRORS:
                self.revoke()
                return
            except TRANSPORT_ERRORS:
                self.async_set_update_error(UpdateFailed("NAS disconnected"))
            reconnect = True
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    def allowed(self, action: str) -> bool:
        return (
            not self.revoked
            and self.last_update_success
            and not self.data.stale
            and COMMANDS.get(action) in self.data.scopes
        )

    async def command(self, action: str) -> None:
        if not self.allowed(action):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_permitted"
            )
        try:
            await self.api.command(action)
        except AUTH_ERRORS:
            self.revoke()
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_permitted"
            ) from None
        except CommandRejected:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="rejected"
            ) from None
        except TRANSPORT_ERRORS:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="unknown_result"
            ) from None


type NasEntry = ConfigEntry[Coordinator]
