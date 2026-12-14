"""Integration tests with ephemeral credentials and simulated NAS hardware."""

import json
import ssl
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.panasms import api, button, config_flow, coordinator, sensor

DEVICE = "1" * 64
TOKEN = "2" * 64
PAIRING = f"{DEVICE}.{TOKEN}"


def state(**updates):
    return {
        "id": DEVICE,
        "name": "NAS",
        "observedAt": 1797251000,
        "version": 1,
        "stale": False,
        "scopes": ["monitor"],
        "sensors": {"cpu": 0, "fan": 900},
        **updates,
    }


def cert(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "nas.local")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    path = tmp_path / "test.pem"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(path)
    return tls, certificate.fingerprint(hashes.SHA256()).hex()


@pytest.mark.asyncio
async def test_tls_revoke_and_no_redirects(tmp_path, monkeypatch):
    tls, pin = cert(tmp_path)
    seen = []
    status = 200

    async def serve(request):
        seen.append(request.path)
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        if status == 307:
            raise web.HTTPTemporaryRedirect("/unsafe")
        if status == 401:
            raise web.HTTPUnauthorized
        if request.path == "/v1/events":
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_json(state(sensors={"cpu": 12}))
            await ws.close()
            return ws
        if request.method == "POST":
            assert await request.json() == {"action": "backup"}
            return web.Response(status=202)
        return web.json_response(state())

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", serve)
    server = TestServer(app, scheme="https")
    await server.start_server(ssl=tls)
    monkeypatch.setattr(api, "PORT", server.port)
    try:
        async with aiohttp.ClientSession(middlewares=(api.reject_redirects,)) as http:
            with pytest.raises(aiohttp.ServerFingerprintMismatch):
                await api.Client(http, server.host, PAIRING).state()
            assert not seen
            client = api.Client(http, server.host, pin + "." + TOKEN)
            assert (await client.state()).nas_id == DEVICE
            stream = client.events()
            assert (await anext(stream)).value("cpu") == 12
            await stream.aclose()
            await client.command("backup")
            status = 307
            for call in (
                client.state(),
                anext(client.events()),
                client.command("backup"),
            ):
                with pytest.raises(api.InvalidResponse):
                    await call
            assert "/unsafe" not in seen
            status = 401
            for call in (
                client.state(),
                anext(client.events()),
                client.command("backup"),
            ):
                with pytest.raises(api.AuthenticationError):
                    await call
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_discovery_and_manual_pairing():
    host = "192.0.2.1"
    ip = ip_address(host)
    discovery = ZeroconfServiceInfo(
        ip, [ip], 18444, "nas.local.", "_panasms._tcp.local.", "NAS", {"id": DEVICE}
    )
    flow = config_flow.PaNasMsFlow()
    flow.context = {"source": "zeroconf"}
    flow.hass = Mock()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    form = await flow.async_step_zeroconf(discovery)
    assert form["step_id"] == "user"
    flow.async_set_unique_id.assert_awaited_once_with(DEVICE)
    data = form["data_schema"]({api.PAIRING: PAIRING})
    assert data["host"] == host
    with (
        patch.object(config_flow, "session"),
        patch.object(config_flow, "Client") as factory,
    ):
        factory.return_value.state = AsyncMock(
            return_value=api.Snapshot.parse(state(id="3" * 64))
        )
        result = await flow.async_step_user(data)
        assert result["reason"] == "wrong_device"
        flow.discovered_id = None
        flow.context = {"source": "user"}
        flow.async_create_entry = Mock(return_value={"result": "created"})
        result = await flow.async_step_user(data)
        assert result["result"] == "created"
        flow.async_set_unique_id.assert_awaited_with("3" * 64)
        flow.async_create_entry.assert_called_once_with(title="NAS", data=data)
        result = await flow.async_step_user({"host": "http://x@bad", api.PAIRING: "no"})
        assert set(result["errors"]) == {"host", api.PAIRING}


@pytest.mark.asyncio
async def test_multi_device_identity_and_scopes():
    def hub(nas_id):
        c = Mock()
        c.last_update_success = True
        c.revoked = False
        c.data = api.Snapshot.parse(state(id=nas_id))
        c.allowed = lambda action: coordinator.Coordinator.allowed(c, action)
        c.api.command = AsyncMock()
        c.command = lambda action: coordinator.Coordinator.command(c, action)
        return c

    a, b = hub(DEVICE), hub("3" * 64)
    cpu = sensor.NasSensor(a, sensor.SENSORS[0])
    assert cpu.unique_id != sensor.NasSensor(b, sensor.SENSORS[0]).unique_id
    assert cpu.unique_id == sensor.NasSensor(hub(DEVICE), sensor.SENSORS[0]).unique_id
    assert cpu.available and cpu.native_value == 0
    assert not sensor.NasSensor(a, sensor.SENSORS[1]).available
    entry = Mock(runtime_data=a)
    controls = []
    await button.async_setup_entry(Mock(), entry, controls.extend)
    assert not controls
    with pytest.raises(HomeAssistantError):
        await a.command("reboot")
    a.api.command.assert_not_awaited()
    a.data = api.Snapshot.parse(state(scopes=["monitor", "backup"]))
    a.async_add_listener.call_args.args[0]()
    assert [item.key for item in controls] == ["backup"]
    await controls[0].async_press()
    a.api.command.assert_awaited_once_with("backup")
    a.data = api.Snapshot.parse(state(stale=True, scopes=["monitor", "backup"]))
    assert not controls[0].available and not cpu.available
    a.data = api.Snapshot.parse(state())
    assert not controls[0].available
    with pytest.raises(HomeAssistantError):
        await controls[0].async_press()
    assert a.api.command.await_count == 1


@pytest.mark.asyncio
async def test_reconnect_and_revocation():
    c = Mock()
    c.revoked = False
    c.revoke = lambda: coordinator.Coordinator.revoke(c)
    c.api.state = AsyncMock(return_value=api.Snapshot.parse(state()))
    failures = iter([TimeoutError(), api.AuthenticationError()])

    async def events():
        yield api.Snapshot.parse(state(sensors={"cpu": 2}))
        raise next(failures)

    c.api.events = events
    with patch.object(coordinator.asyncio, "sleep", AsyncMock()):
        await coordinator.Coordinator.listen(c)
    assert c.revoked
    c.config_entry.async_start_reauth.assert_called_once_with(c.hass)
    c.api.state.assert_awaited_once()
    assert c.async_set_update_error.call_count == 2
    assert [
        args.args[0].value("cpu") for args in c.async_set_updated_data.call_args_list
    ] == [2, 0, 2]


def test_protocol_and_translations():
    for invalid in [
        state(version=2),
        state(id="3" * 64),
        state(stale="no"),
        state(scopes=[]),
        state(sensors=None),
    ]:
        with pytest.raises(api.InvalidResponse):
            api.Snapshot.parse(invalid, DEVICE)
    assert api.normalize_host("2001:db8::1") == "2001:db8::1"
    for language in ("en", "ru", "uk"):
        data = json.loads(
            (
                Path(api.__file__).parent / "translations" / f"{language}.json"
            ).read_text()
        )
        assert set(data["entity"]["sensor"]) == {
            s.translation_key for s in sensor.SENSORS
        }
        assert set(data["entity"]["button"]) == set(api.COMMANDS)
