# Product acceptance matrix

The [release checks](builds.md#release-acceptance) cover a signed candidate.
The tables below define additional checks and the limits of each result.
Keep the results in a private report. Record the issue, row, build and module
revisions, OS, architecture, devices, inputs, outcome and evidence location.
Use a separate result for each combination. Record pass, fail, not tested or
not applicable. Include the reason for a skip and the issue for a failure.

Keep earlier passes with their original versions and environments. A new
candidate can reuse a release report only when the release runner accepts the
match. A new failure gets its own entry. Keep credentials, account names,
network addresses and authenticated traces out of public artifacts.

## [Failure and recovery](https://github.com/PaNasMs/panasms/issues/115)

Run disruptions only on an isolated guest or disposable lab hardware with
scratch storage, known-good snapshots and independent console access. Disconnect
real data disks and shared mounts. Restore the baseline between cases.

| Row | Setup and intervention | Pass criteria |
| --- | --- | --- |
| R1 | Start a multi-gigabyte copy to removable storage. In separate runs detach the target or cut power after the first written block. | On reboot the source digest matches, storage assembles, no partial destination is published and the job records failure or interruption without replay. |
| R2 | On disposable MD 1.2 devices convert RAID1 to RAID5, RAID5 to RAID6 and RAID6 to RAID5 with one spare. Save the recovery file outside the array. Pause and resume each conversion. In a separate run interrupt the guest during an active reshape. | Record the UUID, member roles, checkpoint, file hashes and capacity before and after. Recovery uses the correct array and checkpoint. A missing recovery file must stop unsafe continuation. Verify the filesystem separately. |
| R3 | Test NetworkManager and native networkd independently. Confirm one change, let another expire after a browser reload, then restart the guest while a third awaits confirmation. | Confirmation persists. The server deadline survives reload. The expired or unconfirmed setup restores the original address, routes, DNS and access. |
| R4 | Run a transfer across a panel restart and a reconnect. In separate runs request cancellation while queued and while running, then fill a disposable state volume. | The job keeps its identity. The UI reconciles progress and terminal state. An uncertain result requires review. A full volume blocks further mutations until recovery. |
| R5 | On Debian 13 amd64 and arm64, Ubuntu 24.04 amd64, Raspberry Pi OS 13 arm64 and Armbian based on Debian 13 arm64, record each supported environment separately. | Verify a clean install, reboot, PAM login, service health, upgrade and rollback. Record emulation separately from hardware. See [installation scope](install.md). |

Run the following checks from the backend checkout with Go, PAM development
headers and a D-Bus daemon. Leave the live test environment variables unset.
Use the named test results to distinguish skipped device cases from passes.

```sh
go test -count=1 -tags pam -race -v ./internal/management ./internal/system \
  ./internal/systemops/network ./internal/systemops/networkaccess \
  ./internal/systemops/networknative ./internal/systemops/networkd \
  ./internal/systemops/raid ./internal/systemops/systemupdates \
  ./internal/systemops/modulelifecycle
```

## [Roles and accessibility](https://github.com/PaNasMs/panasms/issues/116)

Use the [interface checklist](../docs/ui-design-guidelines.md#12-review-and-acceptance).
Record role, route, language, theme, viewport and input method for each result.
Link a specific UX issue for a repair.

| Row | Environment | Coverage |
| --- | --- | --- |
| A1 | Packaged amd64 core with two disposable Linux accounts | PAM sign-in, Profile reload, session identity and role, notification settings returning 200 for admin and 403 for member, Users route access and logout invalidation. |
| A2 | Synthetic Profile and Sections in Chromium | Both roles, English, Russian and Ukrainian, four themes and 320, 390, 768, 1024 and 1440 CSS pixels. Check the skip link, keyboard opening, role-specific Users link, Escape and focus return, reduced motion and opaque menu heading contrast. |
| A3 | Full Chromium with temporary profiles | Verify 400% browser zoom from 1280 pixels. Separately double the root font size. Open the shared dialog, reach its field and decisions, dismiss and check focus. |
| A4 | Installed panel with dedicated member and admin accounts | Repeat A1. Check real wallpaper, controls, errors and focus contrast, forced colors and reduced transparency. Repeat with a screen reader and record actual announcements on navigation, errors and recovery. |
| A5 | Phone with the software keyboard visible | In portrait and landscape, edit the final field, submit an invalid value, correct it and cancel. Check scroll, focus, visibility of the error and access to all decisions. |

The browser job runs A1 and A2 on current builds. For A3, install full
Chromium with the frontend's Playwright package or set CHROME_PATH to Chrome.
Run these commands from the shared checkout with matching frontend sources
and locked dependencies. The transparency test starts its own Vite server.

```sh
node scripts/acceptance/zoom.mjs frontend
(cd frontend && node tests/reduced-transparency-browser.mjs)
```

A2 measures the heading against the opaque Sections panel only. A3 uses an
English test form. Keep manual and device results separate.

## [Backup](https://github.com/PaNasMs/panasms/issues/117)

| Row | Setup | Pass criteria |
| --- | --- | --- |
| B1 | In the Backup checkout run the commands below with restic installed. | The restore matches the source, retention preserves recovery, a failed backup does not prune, and a mismatched recovery target is rejected. Check that the real restic test ran. |
| B2 | Use separate empty test destinations on Google Drive and Dropbox. Grant access to dedicated test accounts. | Back up two versions, verify, restore to a fresh folder and compare SHA-256. Revoke the grant, confirm the next run fails without pruning, reconnect and verify again. |
| B3 | Use a dedicated private GitHub repository and a synthetic platform configuration under 32 MiB. | Check the encrypted draft release asset and completion receipt, restore, compare the content and verify no payload entered Git history. |
| B4 | Boot a clean replacement VM and, separately, spare physical media on compatible hardware. Keep the original media disconnected. | Import the existing repository using the separately stored recovery password. Review the plan before applying it. Verify ownership, database integrity, services, restored application state and hashes after reboot. |
| B5 | Use a screen reader with Backup. | Check repository selection and reconnect, required fields, dirty dismissal, focus return, restore confirmation, progress and recovery errors. Record the reader, browser and language. |

```sh
restic version
go test -race -count=1 -v ./...
python3 scripts/test_recovery.py
npm run build
node scripts/test_task_history.mjs
npm run test:repository-navigation
```

## [File Drop and direct access](https://github.com/PaNasMs/panasms/issues/118)

| Row | Setup | Pass criteria |
| --- | --- | --- |
| D1 | Run the isolated writer probe below. | Two unprivileged UIDs cannot read or write each other's private inbox. Verify UID, GID, mode, a conflict suffix, SHA-256 over 128 MiB plus 17 bytes and cleanup after short and oversized streams. |
| D2 | Use two panel accounts in turn and Android Quick Share on a shared LAN. Repeat on a second handset. | Only the intended recipient can approve. Compare the PIN each time. Verify decline, expiry, an interrupted transfer, duplicate names, ownership and the source and destination digests. |
| D3 | Connect a USB Ethernet gadget to Linux, Windows and macOS clients separately. Repeat with a second compatible controller and a data cable. | Verify enumeration, DHCP, the bound route, panel access and a 16 MiB round trip by hash. Disconnect and reconnect. Record captive DNS, redirect and actual popup separately. Preserve the existing default route. |
| D4 | Test an onboard Wi-Fi adapter and a USB adapter with supported AP mode. Use an isolated uplink and a phone. | Verify association, lease, DNS, access and reconnect after unplugging the adapter. Verify that a busy adapter retains its profile. Record the driver, firmware and client OS. |

The writer test uses the same Debian image as the browser job. Pull that
image once. From the shared checkout on Linux run the following commands
with a matching File Drop checkout and a local Docker daemon.

```sh
docker pull debian@sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4
work=$(mktemp -d)
(cd modules/file-drop && go test -race -count=1 ./... && go build -o "$work/server" ./cmd/server)
bash scripts/acceptance/file-drop.sh "$work/server"
```

D1 runs the module's writer directly in a networkless container. D2 checks
the actual protocol and recipient selection. Remembered devices and automatic
acceptance remain outside this matrix.
