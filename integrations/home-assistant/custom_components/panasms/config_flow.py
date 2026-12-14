"""Pair a NAS explicitly, even when discovered by mDNS."""

from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .api import (
    AUTH_ERRORS,
    DOMAIN,
    HEX,
    PAIRING,
    PORT,
    TRANSPORT_ERRORS,
    Client,
    normalize_host,
    parse_pairing,
)
from .coordinator import session


class PaNasMsFlow(ConfigFlow, domain=DOMAIN):
    """Match the authenticated API identity, never just a network address."""

    VERSION = 1
    discovered_id: str | None = None
    discovered_host: str = ""

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        nas_id = discovery_info.properties.get("id")
        if (
            not isinstance(nas_id, str)
            or not HEX.fullmatch(nas_id)
            or discovery_info.port != PORT
        ):
            return self.async_abort(reason="invalid_discovery")
        await self.async_set_unique_id(nas_id)
        self._abort_if_unique_id_configured()
        self.discovered_id = nas_id
        self.discovered_host = discovery_info.host
        self.context["title_placeholders"] = {"host": self.discovered_host}
        return await self.async_step_user()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._pair("user", user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._pair("reauth_confirm", user_input, self._get_reauth_entry())

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._pair(
            "reconfigure", user_input, self._get_reconfigure_entry()
        )

    async def _pair(
        self,
        step: str,
        user_input: dict[str, Any] | None,
        entry: ConfigEntry | None = None,
    ) -> ConfigFlowResult:
        host = entry.data[CONF_HOST] if entry else self.discovered_host
        expected = entry.unique_id if entry else self.discovered_id
        errors = {}
        if user_input is not None:
            host = user_input[CONF_HOST]
            code = user_input[PAIRING].strip()
            try:
                host = normalize_host(host)
            except ValueError:
                errors[CONF_HOST] = "invalid_host"
            try:
                parse_pairing(code)
            except ValueError:
                errors[PAIRING] = "invalid_auth"
            if not errors:
                http = session(self.hass, auto_cleanup=False)
                try:
                    snapshot = await Client(http, host, code).state()
                except AUTH_ERRORS:
                    errors["base"] = "invalid_auth"
                except TRANSPORT_ERRORS:
                    errors["base"] = "cannot_connect"
                else:
                    if expected and expected != snapshot.nas_id:
                        return self.async_abort(reason="wrong_device")
                    data = {CONF_HOST: host, PAIRING: code}
                    if entry:
                        return self.async_update_reload_and_abort(
                            entry, data_updates=data, title=snapshot.name
                        )
                    await self.async_set_unique_id(snapshot.nas_id)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title=snapshot.name, data=data)
                finally:
                    http.detach()
        return self.async_show_form(
            step_id=step,
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_HOST, default=host): str,
                    probatio.Required(probatio.Secret(PAIRING)): TextSelector(
                        TextSelectorConfig(
                            type=TextSelectorType.PASSWORD, autocomplete="off"
                        )
                    ),
                }
            ),
            errors=errors,
        )
