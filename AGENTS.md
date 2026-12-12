# PaNasMs project instructions

## Interface design and implementation

- Before designing, implementing or reviewing any interface in the core or a
  module, read [the PaNasMs interface design standard](docs/ui-design-guidelines.md)
  and follow its applicable requirements and acceptance checklists. It is the
  single source of truth for UI/UX, including dialogs and toast notifications.
- This applies to pages, settings, profile, widgets, navigation, forms, tables,
  dialogs, pickers, notifications and background-task presentation in all modules.
- Reuse shared components, semantic tokens and module SDK contracts. Fix shared
  behavior in the shared layer rather than creating per-module visual/interaction
  variants. Consult the guide before extending a shared component.
- Apply the guide's design workflow before coding. Verify the changed states and
  transitions; report untested cases honestly. A build or screenshot alone does
  not establish accessibility or complete conformance.
- Current explicit user instructions take precedence. When an accepted design
  decision changes a rule, update the canonical standard and affected references.
  Record other exceptions by rule ID, rationale, owner and review condition.
- Public documentation and code/review artifacts use English. UI changes must
  support English (default/fallback), Russian and Ukrainian and both themes.
- In a standalone component checkout, read the same published standard at
  https://github.com/PaNasMs/panasms/blob/main/docs/ui-design-guidelines.md.
  Do not maintain a competing copy of the rules in a component repository.

## Documentation boundary

- `docs/ui-design-guidelines.md` is explicitly public in the main repository.
  Other local `docs/` contents are private plans, research and working records;
  never add the directory wholesale or publish its nested Git repository.
- Keep session notes and implementation/deployment history outside `AGENTS.md`.

## Delivery workflow

- Make all changes to PaNasMs project repositories through feature branches and
  pull requests, including code, documentation and configuration. Do not push
  changes directly to the default branch unless the user explicitly requests it.
- Before merging, run the available automatic reviews (including CodeRabbit and
  Sourcery where installed), wait for them to finish on the latest PR revision,
  and address actionable findings. Explain any dismissed findings in the PR.
  Re-run reviews after relevant fixes and require successful applicable CI checks.
  If automatic review is unavailable or does not support the change, record that
  limitation in the PR and report it; do not present a skipped review as passed.
- The owner explicitly authorizes creating and merging pull requests in the
  PaNasMs project repositories without separate confirmation (2026-10-07).
  These are project repositories, not external upstream repositories.

- After completing requested code changes, commit and push the affected public
  repositories to GitHub, wait for successful builds/publication, and install the
  freshly built version on the physical NAS by default. This is standing owner
  authorization (2026-10-04); do not ask again for routine updates.
- Verify build provenance, installed versions, service health and the changed
  behavior. Report build/deployment failures and untested cases honestly.
- Respect explicit requests to discuss only, defer deployment or pause work.
  Preserve unrelated changes and never publish private documentation or secrets.

- Use the automated acceptance checks in [the build guide](documentation/builds.md)
  for pull requests and installed Testing candidates. Reuse the report for the
  exact candidate. Inspect a failed scenario or an explicitly uncovered case
  before repeating a browser or host test manually.
