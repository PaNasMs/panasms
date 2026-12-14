# PaNasMs for Home Assistant

This custom integration connects Home Assistant directly to a PaNasMs NAS on
your local network. It uses cached measurements and a WebSocket subscription.
It needs no MQTT broker. The integration targets Home Assistant Core 2026.12.

## Install and pair

1. Copy the entire `custom_components/panasms` directory from this folder into
   `<Home Assistant configuration directory>/custom_components/panasms`.
   Confirm that `manifest.json` is directly inside `panasms`. Restart Home
   Assistant.
2. On the NAS, replace `USER` with a PaNasMs administrator's Linux username.
   Run the following command to create a monitoring credential.

   ```sh
   sudo /usr/lib/panasms/panasms-admin home-assistant pair USER
   ```

   Keep the grant ID for revocation. Treat the pairing code like a password.
   It contains the SHA-256 fingerprint of the NAS certificate and a bearer
   token. Keep it out of logs, screenshots and automations.
3. On first setup, wait for the NAS to finish active work, then restart its
   core service with `sudo systemctl restart panasms-core`. Home Assistant
   must be able to reach TCP port 18444 on the NAS. Keep this port on the
   local network.
4. Open **Settings → Devices & services** in Home Assistant. Choose the
   discovered PaNasMs device or select **Add integration → PaNasMs**.
   Confirm the NAS address and enter the pairing code. Enter only a hostname
   or IP address, without a scheme, port or path. The client checks the
   certificate before sending the token and rejects redirects.
5. Check that the CPU and memory sensors match the NAS. Add each additional
   NAS separately. Multiple network interfaces on the same NAS share a device
   identity. Use **Reconfigure** with the correct address and pairing code if
   the device moves to a different address.

## Access and controls

Monitoring includes CPU and memory usage, system free space, temperature, fan
speed, receive and send rates, task count, RAID degradation, disk warnings,
maximum disk temperature, storage space and the current cooling profile.
Unavailable readings stay unavailable. After a disconnect, the client fetches
a fresh snapshot and reconnects with delays of up to one minute.

When creating a grant, append only the options needed by this Home Assistant
instance. For example, `pair USER cooling` allows profile changes.

| Option | Additional controls |
| --- | --- |
| `cooling` | Select quiet, balanced or performance cooling |
| `backup=PLAN_ID` | Start the specified existing backup plan |
| `power` | Restart or shut down the NAS |

Anyone who can press these buttons in Home Assistant can trigger the granted
actions. Keep monitoring access separate from power controls unless you need
them. A successful press means the NAS accepted the request. Check the NAS
before repeating a command after a timeout.

To revoke access, replace `ID` with the grant ID on the NAS.

```sh
sudo /usr/lib/panasms/panasms-admin home-assistant revoke ID
```

Home Assistant marks the entities unavailable when the NAS rejects the
credential. To restore access, create a new grant for the same NAS and enter
its code in the reauthentication flow. Removing the integration from Home
Assistant does not revoke the NAS grant.

## Test locally

From this directory, in an isolated Python 3.14 environment, install
`homeassistant==2026.12.2`, `pytest` and `pytest-asyncio`. Run
`python -m pytest -q`. The tests use temporary certificates and a loopback
server. They need no NAS credentials and send no commands to physical devices.
