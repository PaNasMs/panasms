"""Authenticated local PaNasMs v1 transport."""

import asyncio
import json
import math
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from ipaddress import ip_address
from typing import Any

import aiohttp
from yarl import URL

DOMAIN = "panasms"
PORT = 18444
PAIRING = "pairing_code"
HEX = re.compile("[0-9a-f]{64}")
COMMANDS = {
    "reboot": "power",
    "poweroff": "power",
    "quiet": "cooling",
    "balanced": "cooling",
    "performance": "cooling",
    "backup": "backup",
}


class AuthenticationError(Exception):
    """The device rejected its pairing or certificate."""


class InvalidResponse(Exception):
    """The response did not match the paired device or protocol."""


class CommandRejected(Exception):
    """The device did not accept a command."""


def parse_pairing(value: str) -> tuple[str, str]:
    pin, _, token = value.strip().partition(".")
    if not HEX.fullmatch(pin) or not HEX.fullmatch(token):
        raise ValueError("Invalid pairing code")
    return pin, token


def normalize_host(value: str) -> str:
    host = value.strip().rstrip(".")
    try:
        return str(ip_address(host))
    except ValueError:
        if len(host) > 253 or not all(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", part)
            for part in host.split(".")
        ):
            raise ValueError("Invalid host") from None
        return host.lower()


async def reject_redirects(request, handler):
    """Reject WebSocket redirects too, before aiohttp follows them."""
    response = await handler(request)
    if 300 <= response.status < 400:
        response.close()
        raise InvalidResponse("Redirect refused")
    return response


@dataclass(frozen=True)
class Snapshot:
    nas_id: str
    name: str
    observed_at: float
    stale: bool
    scopes: frozenset[str]
    sensors: dict[str, Any]

    @classmethod
    def parse(cls, data: Any, expected: str | None = None) -> "Snapshot":
        if not isinstance(data, dict):
            raise InvalidResponse
        nas_id = data.get("id")
        name = data.get("name")
        scopes = data.get("scopes")
        sensors = data.get("sensors")
        when = data.get("observedAt")
        if (
            type(data.get("version")) is not int
            or data["version"] != 1
            or not isinstance(nas_id, str)
            or not HEX.fullmatch(nas_id)
            or expected is not None
            and nas_id != expected
            or not isinstance(name, str)
            or not name.strip()
            or not isinstance(scopes, list)
            or "monitor" not in scopes
            or not all(isinstance(s, str) for s in scopes)
            or not isinstance(sensors, dict)
            or type(when) not in (int, float)
            or not 0 <= when < 1e12
            or not isinstance(data.get("stale"), bool)
        ):
            raise InvalidResponse
        return cls(nas_id, name, when, data["stale"], frozenset(scopes), sensors)

    def value(self, key: str):
        value = self.sensors.get(key)
        if key == "coolingProfile":
            return value if isinstance(value, str) and value else None
        if (
            type(value) in (float, int)
            and -1e30 < value < 1e30
            and math.isfinite(value)
        ):
            return value
        return None


class Client:
    """One certificate pin, credential and NAS per client."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        code: str,
        nas_id: str | None = None,
    ):
        pin, token = parse_pairing(code)
        self._session = session
        self._ssl = aiohttp.Fingerprint(bytes.fromhex(pin))
        self._auth = {"Authorization": "Bearer " + token}
        self._url = URL.build(scheme="https", host=normalize_host(host), port=PORT)
        self._id = nas_id

    async def state(self) -> Snapshot:
        async with (
            asyncio.timeout(12),
            self._session.get(
                self._url / "v1/state",
                headers=self._auth,
                ssl=self._ssl,
                allow_redirects=False,
            ) as response,
        ):
            if response.status in (401, 403):
                raise AuthenticationError
            if response.status != 200:
                raise InvalidResponse
            snapshot = Snapshot.parse(await response.json(), self._id)
            self._id = snapshot.nas_id
            return snapshot

    async def command(self, action: str) -> None:
        if action not in COMMANDS:
            raise CommandRejected
        async with (
            asyncio.timeout(15),
            self._session.post(
                self._url / "v1/commands",
                headers=self._auth,
                ssl=self._ssl,
                allow_redirects=False,
                json={"action": action},
            ) as response,
        ):
            if response.status == 401:
                raise AuthenticationError
            if response.status != 202:
                raise CommandRejected

    async def events(self) -> AsyncIterator[Snapshot]:
        try:
            async with asyncio.timeout(12):
                socket = await self._session.ws_connect(
                    self._url.with_scheme("wss") / "v1/events",
                    headers=self._auth,
                    ssl=self._ssl,
                    max_msg_size=65536,
                    heartbeat=20,
                )
        except aiohttp.WSServerHandshakeError as err:
            if err.status in (401, 403):
                raise AuthenticationError from err
            raise
        async with socket:
            while True:
                async with asyncio.timeout(20):
                    message = await socket.receive()
                if message.type != aiohttp.WSMsgType.TEXT:
                    raise InvalidResponse
                yield Snapshot.parse(json.loads(message.data), self._id)


AUTH_ERRORS = (AuthenticationError, aiohttp.ServerFingerprintMismatch)
TRANSPORT_ERRORS = (aiohttp.ClientError, TimeoutError, InvalidResponse, ValueError)
