# Synology Drive integration assessment

Decision for [CLOUD-02](https://github.com/PaNasMs/panasms/issues/106), December 2026.
Keep QuickConnect ID support unadvertised. A direct HTTPS feasibility test can
answer questions about Drive access independently. It cannot satisfy a requirement
to reach a server with only its QuickConnect ID.

## Supported capabilities

| Interface | What Synology documents | Authentication and reachability | PaNasMs decision |
| --- | --- | --- | --- |
| [Drive through Office Suite APIs](https://www.synology.com/en-global/dsm/feature/productivityapi) | File upload, management and file-change webhooks | Access to the detailed developer documentation requires a Synology Account and an application. Runtime credentials, scopes, session renewal and MFA still need verification. | Candidate for a direct HTTPS prototype. No production connector yet. |
| [QuickConnect](https://kb.synology.com/en-in/DSM/tutorial/Which_services_support_QuickConnect) | Synology lists its own Drive applications and excludes third-party applications and services. | An ID identifies a destination. It gives a third-party client no documented session or relay contract. | Blocked pending vendor support. Do not scrape redirects, persist temporary relay hosts or send credentials to a guessed endpoint. |
| [File Station API](https://global.download.synology.com/download/Document/Software/DeveloperGuide/Package/FileStation/All/enu/Synology_File_Station_API_Guide.pdf) | DSM file operations | DSM API discovery and session login on a reachable server | Separate file service. Drive team spaces, revisions and change tracking remain unverified. |
| [WebDAV Server](https://kb.synology.com/en-sg/DSM/tutorial/How_to_access_files_on_Synology_NAS_with_WebDAV) | File access through an enabled WebDAV service | A reachable HTTPS endpoint and a permitted user | Could support a separately named WebDAV connection. No automatic fallback from Drive. |

These findings come from public documentation. No DSM login, remote writes or
QuickConnect relay tests were performed. Access to the developer portal and
authorization to read a user's files are separate decisions.

## Bounded prototype

1. Obtain the [Drive API reference](https://office-suite-api.synology.com/) and
   record the supported DSM and Drive Server versions. Require a documented
   non-admin flow with session renewal, revocation and MFA handling. Keep
   credentials in the core broker. Grant only the selected account to Cloud Sync.
2. Use one test NAS, one non-admin user and one disposable folder. Start with
   read-only listing over certificate-verified HTTPS. Check stable server,
   account and folder IDs, permissions, pagination, Unicode and renames.
   Stop on server or account changes.
3. Prove an outbound change feed or a bounded metadata reconciliation strategy.
   Webhooks alone require inbound reachability. Test missed events, cursor expiry
   and restart. Commit the cursor with queued work in SQLite. An unchanged poll
   must leave local data disks asleep. Report remote scans and their cost.
4. Only after read-only tests pass, upload a disposable file and interrupt a
   download. Verify resume, size and content hashes. Exercise simultaneous edits,
   duplicate names, quota, 2FA renewal and access loss. Missing access must never
   count as an empty folder. Keep two-way deletion disabled during this trial.
5. For QuickConnect, require a vendor-supported third-party procedure before
   testing ID discovery, TLS and relay rotation across two networks. Verify
   identity continuity, transfer limits and timeout recovery. Until then, keep
   the ID option unavailable. A direct address or VPN needs a separate choice.

Proceed to an implementation proposal only with a documented API contract,
repeatable test evidence and an explicit choice of connection method.
