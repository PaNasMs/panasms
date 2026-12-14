# Automated PaNasMs builds

The installation/update pipeline builds the current PaNasMs management
system as Debian packages. It does not produce a bootable SD-card image or
replace the underlying Linux distribution. Target base: Debian 13 (Trixie),
including the ARM64 Raspberry Pi OS based on it; AMD64 also targets Ubuntu 24.04 LTS. Hardware-dependent functionality
still depends on the host. An AMD64 build passing CI does not certify every PC.

## Triggers and downloads

- Pushes to `main` and pull requests in `panasms`, `backend` and `frontend` run
  **Build PaNasMs**. Component repositories call the same reusable workflow,
  pinned to a reviewed commit in `panasms`; they need no cross-repository write
  token or stored NAS credentials.
- The triggering component is built at that exact commit (the merge commit for
  a pull request), paired with the other component's resolved `main`. Both target
  architectures use the same resolved source commits.
- Manual runs in `panasms` can choose backend/frontend branches, tags or commits.
- Successful main-branch builds are eligible for the signed testing channel.
  Stable publication requires a `vMAJOR.MINOR.PATCH` tag and committed
  `release-lock.json` in `panasms`. PR and feature-branch builds are not published.
- Open **Actions → Build PaNasMs → successful run → Artifacts** in the repository
  that triggered the run. Root runs are listed
  [here](https://github.com/PaNasMs/panasms/actions/workflows/build.yml).
- Download `panasms-debian13-arm64-<run>-<attempt>` for Raspberry Pi or the `amd64`
  equivalent for x86-64. Artifacts expire after 30 days and are not stable releases.

Each archive contains the core `.deb`, `build-manifest.json` and `SHA256SUMS`.
The ARM64 archive also contains the optional, hardware-specific cooling `.deb`.
The core package includes the SPA, Go services, PAM integration, Python adapters,
service units and administration tools. Modules remain independently versioned
and distributed through the module registry.

## Versions and verification

The core base version is `backend/VERSION`, and it must match frontend
`package.json`. Testing builds append `~dev.<UTC timestamp>.<run ID>.<attempt>`,
so repeated builds are distinguishable and sort **below** the corresponding stable
version. Stable tags use the matching release version and pinned component commits.
Right after a stable tag, raise the base version in `backend/VERSION` and frontend
`package.json` to the next patch version. Otherwise every later testing build sorts
below the stable release, and a NAS that installed it cannot take any testing build.
Make the change on branches with the same name in both repositories so their pull
requests build as a pair.

The cooling package is built separately. The updater upgrades it together with the
core when it is already installed, and never installs it on its own. The NAS chooses
its channel and installation policy; creating a build alone does not request
installation on a device.

The manifest records exact workspace/backend/frontend commits, requested refs,
architecture, build run, compiler/runtime versions, Debian container digest and
package SHA-256 hashes. Inspect it before using an artifact. After extracting:

```sh
sha256sum --check SHA256SUMS
dpkg-deb --info ./panasms-prototype_<version>_<architecture>.deb
```

Checksums detect damaged or mismatched files; these artifacts are **not signed**
update manifests. Do not treat them as a trusted automatic-update channel.
The Actions upload additionally provides GitHub's artifact integrity check.
The separate [update publisher](https://github.com/PaNasMs/updates) verifies
eligible successful builds, retains packages in GitHub Releases and publishes
signed APT metadata and channel manifests through GitHub Pages.

## Build and test boundaries

The native ARM64 and AMD64 runners use a pinned Debian 13 container image.
Actions are pinned by commit; Go is pinned to a patch version, npm uses the
checked-in lockfile, and Go uses its module sums. Node follows the Node 24 line.
Debian build dependencies receive the distribution's current updates. This
captures source provenance but is not a claim of bit-for-bit reproducibility.

Before publishing artifacts, each job runs Go/PAM tests, Go vet, race tests,
Python unit tests, frontend unit tests, TypeScript checks and a production bundle.
Package validation checks Debian metadata, all three Go ELF architectures,
dynamic library resolution, required runtime files, shell-hook syntax, Python
syntax and artifact checksums. APT also simulates installation of every built
package with an empty installed-package status database and recommendations disabled,
checking that core dependencies can be resolved from Debian repositories. ARM64 also
checks core and cooling together with the official Raspberry Pi repository and a
checksum-pinned archive keyring; cooling requires its `raspi-utils` package. A failing job does not upload its packages.

CI does not install packages on a real NAS, run destructive storage/network
integration tests, or validate a physical fan. The existing browser smoke script
is not part of this pipeline; it requires a separate live harness and an updated
scenario. A green build is not hardware or full UI acceptance.

Current backend file-operation tests and frontend translation tests also consume
the Files and Terminal sources. CI resolves and checks out those repositories at
exact commits, recorded as test dependencies in the manifest, and installs Pillow
for thumbnail tests. These module sources are not bundled in the core package.

The `panasms-cooling` package is optional and specific to the verified GPIO27
hardware; do not install it on arbitrary machines. Experimental PWM work is kept
on a separate backend branch and is not included in `main` builds.

## Maintainer workflow

The implementation lives in
[build.yml](../.github/workflows/build.yml),
[resolve-build.py](../scripts/resolve-build.py) and
[build-artifacts.py](../scripts/build-artifacts.py).
Backend and frontend callers pin both the reusable workflow and its `build_ref`
to the same workspace commit. When changing the shared pipeline, test its root
run, then update both caller pins. This prevents a moving build script from being
combined with a different workflow definition.

Pull requests pass their branch name as `paired_ref`. When the other component has
a branch with the same name, the build uses it instead of `main`, so a change that
must land in backend and frontend together is built and checked as one pair.

For local package builds, follow the backend and frontend READMEs. Default
versions are unchanged unless the CI version environment variables are supplied.
Local build orchestration can use the same artifact script with a matching source
manifest and GitHub run metadata; the workflow is the supported CI entry point.

## Publication and installation

The signed update publisher imports eligible builds approximately every 15
minutes. NAS settings control release channel, notification/download/automatic
installation policy and maintenance window. The independent updater checks
compatibility, saves configuration/database and package backups, and supports
interruption recovery and rollback within its documented boundaries.

See the [system update lifecycle](system-updates.md) for the authoritative
release, signing, compatibility and recovery process. The GitHub publisher does
not connect to NAS devices or hold their credentials. No automatic reboot occurs.
A bootable operating-system image remains a separate deliverable.

GitHub references: [native hosted runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners),
[reusable workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows)
and [workflow artifacts](https://docs.github.com/en/actions/how-tos/writing-workflows/choosing-what-your-workflow-does/storing-and-sharing-data-from-a-workflow).

## Installing dependencies

Install a downloaded core package using `sudo apt update` followed by
`sudo apt install ./panasms-prototype_<version>_<architecture>.deb`.
APT downloads its mandatory runtime dependencies, including mdadm, filesystem tools,
NetworkManager/Wi-Fi support and Samba/NFS. Do not use `dpkg -i` as a dependency
installer. This requires accessible distribution repositories; the artifact is not
an offline bundle. Installing the optional cooling package is a separate hardware decision.

AMD64 builds use a pinned Ubuntu 24.04 container to keep the native PAM/glibc baseline compatible with both Ubuntu 24.04 and Debian 13. ARM64 builds retain Debian 13. Runtime shared-library version dependencies are derived with `dpkg-shlibdeps`; artifact names retain the historical `panasms-debian13-` prefix. Build manifests identify the actual container and target distributions.

## Merging validated changes

Use `python3 scripts/merge-checked.py PaNasMs/<repository> <PR-number>` from the
main project checkout. It refuses missing, pending, cancelled, skipped or failed
checks, draft PRs and unresolved mergeability. The merge is pinned to the checked
head commit. Never treat an empty failure list as a successful CI run. After a
runner outage, rerun the complete build so both architecture artifacts share the
same run attempt before publication.

Module PR workflows intentionally skip the tag-only `release` job. After checking
the workflow condition, pass `--allow-skipped-check release` for that exact job.
This exception never allows cancelled, failed or pending jobs and still requires
successful checks; do not use it for tests or architecture builds.

## Release acceptance

The shared build runs the Go contract, PAM, race and frontend unit suites on
amd64 and arm64. Its browser job uses the packaged application and disposable
PAM accounts for an administrator and a member. Synthetic browser cases cover
role-specific navigation, keyboard use, menu heading contrast, rejected operations
and update screens in English, Russian and Ukrainian. See the
[product acceptance matrix](acceptance.md) for additional checks and limits. Read the job report before reproducing
a failure. Keep authenticated NAS browser artifacts on the acceptance host.

After installing a signed Testing candidate, run the following command on the
acceptance host. Use the channel manifest, detached signature and packages for
that version in the same directory. The trusted keyring comes from the backend
checkout. Use a clean frontend checkout at the signed commit with its locked npm
dependencies and Playwright Chromium installed.

```sh
python3 scripts/acceptance/run.py --site "$SITE" --report "$REPORT" \
  --manifest "$PACKAGES/testing.json" --packages "$PACKAGES" \
  --keyring "$BACKEND/packaging/panasms-updates.gpg" \
  --version "$VERSION" --backend-sha "$BACKEND_SHA"
```

For a new candidate, add `--candidate-only` before installation. It verifies
the signed build and finishes the disposable VM matrix first. After installation
use `--candidate-report "$PRE_INSTALL_REPORT"` with a different output path.
The final report reuses that specific candidate's results and runs the physical
checks. With `preserve-registry`, the pre-install phase records the NAS module
registry digest and the installed phase compares it after the update. A single invocation without either option exercises all stages.

The site file is private JSON. For example:

```json
{
  "vm": {
    "pve": "acceptance-lab",
    "template": 200,
    "snapshot": "pre-upgrade",
    "baseline-dir": "/srv/acceptance/previous-release"
  },
  "nas": {
    "ssh-target": "acceptance-nas",
    "preserve-registry": true,
    "frontend": "/srv/acceptance/frontend",
    "credentials": "/srv/acceptance/nas.env"
  }
}
```

The Proxmox SSH account needs permission to clone the named snapshot, attach a
local ISO, and manage its new VM. The snapshot needs disconnected NICs, managed
disks, a working guest agent, an old PaNasMs installation, an enabled module and
a local administrator. The optional baseline directory holds a trusted previous
core package and any offline distribution dependencies. The test restores its
own clone between interruption and normal upgrade, checks rollback, user data,
module services and package state, then removes the clone. The optional
`ssh-config` field selects a local SSH configuration.

The NAS SSH account needs access to the installed-state probe via noninteractive
sudo. Give the Playwright account the lowest panel role that can read its own
profile. Set `PANASMS_E2E_URL`, `PANASMS_E2E_USERNAME` and
`PANASMS_E2E_PASSWORD` in the runner environment or in the owner-only file
named by `credentials`. Set `nas.listener-url` to the actual panel origin if
the web server uses HTTPS or a different port, such as `http://127.0.0.1:8080`.
Use a trusted HTTPS browser URL or the local SSH forward for HTTP. Keep that file outside Git and CI artifacts. The NAS
stage verifies installed files, services and a login, reload and logout.

Each release run checks the signature, hashes, source commits and the associated
hosted CI attempt. It reuses passing browser evidence from that build. For an
older build without the browser job it runs the packaged amd64 browser fixture
locally using Docker. Use a full frontend clone for historical release tests.
The locked 0.2.38 frontend predates the synthetic update and confirmation tests.
It uses a pinned login fixture against the packaged application and records the
newer checks as inapplicable. The private JSON report records each environment separately.
An incomplete or failed check keeps the release from passing acceptance.
