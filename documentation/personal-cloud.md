# Personal cloud design

Proposal for [CLOUD-05](https://github.com/PaNasMs/panasms/issues/111).
The first release would sync selected folders between a NAS and a desktop,
support offline files on mobile and share a single file through an expiring
download link. This proposal requires owner approval before implementation
tickets are created.

## Ownership and first use

Files owns selection, revisions, restore and sharing. Profile owns devices,
second factors and recovery codes. An administrator chooses whether remote
access and guest links are available. Cloud Sync continues to handle external
providers. File Drop continues to receive local Quick Share transfers.
Devices use a dedicated file API. They never receive an administrator session,
a third-party grant or a path outside the signed-in user's selected folders.

1. On a trusted network, the user opens Profile, adds a device and verifies
   the NAS identity on both screens. A short-lived, single-use pairing request
   names the device and requested folders. Closing before approval cancels it.
2. The desktop user selects a local folder and reviews direction, estimated
   bytes, available space and name collisions. Start with an empty destination
   or preview every conflict before copying. The default keeps both versions.
3. Mobile starts with online browsing. Pinning a file makes an offline copy.
   Camera upload is a separate, opt-in, one-way queue. Deleting a phone photo
   never deletes its uploaded copy. Show the last completed sync, pending
   uploads, Wi-Fi restrictions and storage limits. Resume on foreground entry
   when the OS suspends background work.
4. Files shows the last confirmed state and a retry action beside failed items.
   The shared task view shows progress and pause. Closing it leaves accepted
   work running. Revoking a device stops new requests and invalidates queued
   writes. A disconnected device may still hold downloaded copies.

## Sync and recovery

The NAS is authoritative for permissions and revision IDs. Each root has a
stable volume identity, an ordered change journal and a cursor per device.
A change includes object ID, parent, name, revision, kind, size and digest.
Reconcile local, SMB and API changes into the same journal. Use periodic
metadata reconciliation after missed filesystem events. Avoid scanning
sleeping disks when the journal is current.

Clients persist pending operations and their base revisions before transfer.
Stage resumable chunks in a quota-limited area on the same volume. Validate
the size, SHA-256, current permissions and expected revision before atomic
publication. Retrying an operation ID returns its prior result. A crash
between rename and journal commit requires reconciliation before the next
cursor can advance.

| Condition | Result |
| --- | --- |
| Both sides edited the same base | Preserve both versions under distinct names and let the owner compare them. |
| Delete versus edit | Preserve the edit as a recovery copy and present the deletion for review. |
| Same content under a renamed path | Use object identity to apply the rename once. Never infer identity from a hash alone. |
| Missing mount, denied access or expired cursor | Suspend deletes. Revalidate the root and reconcile against a fresh snapshot. |
| Case collision, reserved name or symlink escape | Block that item, name the conflicting paths and continue independent items. |
| Full disk or exhausted version budget | Keep the prior file intact. Report required space and resume after capacity returns. |

Retain replaced revisions and deletion records for a proposed 30 days,
subject to an administrator-set space budget. Never prune an active transfer,
a pinned revision or the only recoverable copy of an unresolved conflict.
Force stale clients to rescan after journal expiry. Restoring creates a new
revision and preserves the displaced version. Show the retention deadline.
Versions on the same volume cannot protect against loss of that volume.

## Remote access and account recovery

Start with LAN or an owner-managed VPN over verified HTTPS. Keep public
access off by default. A future public gateway must expose only the file
and guest endpoints, with independent rate limits and audit events. Never
publish the management panel, SMB or automatic port forwarding. A VPN-only
link requires the recipient to have network access.

Use the system browser with authorization code and PKCE. Bind credentials
to the NAS, user, device and folder scope. Store rotating refresh credentials
in the OS key store. Revoke the device on replay and require sign-in after
a changed NAS identity. Follow [OAuth security best practices](https://www.rfc-editor.org/rfc/rfc9700.html).

Require a second factor for remote enrollment, public sharing and changes to
security settings. Prefer a passkey with user verification. Offer password
plus TOTP and single-use recovery codes. Confirm enrollment before enforcing
it, store recovery code hashes and require fresh verification to replace a
factor. Lost-device recovery revokes sessions and records an audit event.
Document a local owner recovery procedure before enabling remote access.
See [OWASP guidance on MFA](https://cheatsheetseries.owasp.org/cheatsheets/Multifactor_Authentication_Cheat_Sheet.html).

## Guest downloads

Files offers Share for an authorized file. Show its name, pinned revision,
expiry with timezone and required password. Propose 24 hours by default
and a seven-day maximum. The owner can revoke a link or issue a replacement.
Share the password through a separate channel. Never put it in the URL.

Use a 256-bit random capability, retain only its digest and keep it out of
server logs and referrers. Exchange the URL fragment for a short-lived,
HTTP-only, secure guest session after password verification. Use
[Argon2id for password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html).
Limit attempts per source and link. Apply the same unavailable response to
expired, revoked and unknown links. Recheck expiry, revocation, owner access
and the exact revision on every request, including ranges. Terminate active
streams on revocation. Never grant directory listing, writes or panel access.
Disable caching and inline execution. Audit creation, downloads and revocation
without recording secrets. A downloaded copy cannot be recalled.

## Acceptance and decisions

Before rollout, test two desktops and an intermittently connected phone with
a shared folder, competing edits, expired cursors, abrupt restarts, invalid
chunks, removable volume loss, quota exhaustion and permission changes.
Compare file hashes and revision history after recovery. Test pairing replay,
second-factor recovery, device revocation, expired links, range requests and
link revocation during transfer. Check keyboard operation, focus return,
screen readers, all three languages and both themes at 320 to 1440 px.

Owner decisions before splitting work are the client platform order, the
retention and link limits, and whether to add a public gateway after the
VPN-only pilot. The proposed order is the file journal and recovery API,
device enrollment, desktop sync, mobile offline access, then guest links.
