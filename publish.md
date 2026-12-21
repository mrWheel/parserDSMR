<!--
 fileVersion: [3] 21-12-2026 - 10:41

 publish.md - the authoritative publishing guide for parserDSMR
 Copyright (C) 2026  Willem Aandewiel (mrWheel)

 This program is free software: you can redistribute it and/or modify
 it under the terms of the GNU General Public License as published by
 the Free Software Foundation, either version 3 of the License, or
 (at your option) any later version.

 This program is distributed in the hope that it will be useful,
 but WITHOUT ANY WARRANTY; without even the implied warranty of
 MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 GNU General Public License for more details.

 You should have received a copy of the GNU General Public License
 along with this program.  If not, see <https://www.gnu.org/licenses/>.
-->

# Publishing parserDSMR

This is the **single authoritative guide** for publishing parserDSMR. It is
written so that the repository owner can run the entire publishing system
without reading the Python source or the GitHub Actions workflows.

> **Note on `PUBLISHING.md`.** The older `PUBLISHING.md` is kept in the
> repository for the time being, at the owner's request. It describes the
> previous `scripts/release.py` workflow, which has been replaced. Where the
> two documents differ, **this document (`publish.md`) is authoritative.**
> `PUBLISHING.md` should be retired or rewritten in a later change.

---

## 1. Introduction and purpose

parserDSMR is distributed through three official channels. This document
explains how a new version is prepared, verified and published, and how a
partially failed publication is recovered safely.

The guiding principle is: **normal development never publishes.** Commits,
pushes, pull requests, merges, and even changing `PROG_VERSION` never trigger
a registry publication. Publication always requires an explicit, deliberate
action by the repository owner. The one thing a merge does create is a GitHub
development build pre-release when a `PROG_BUILD` increment reaches `main`
(section 8) — a GitHub-only artefact that never reaches any package registry.

## 2. Supported distribution channels

| Channel | How a version reaches it | Who publishes |
|---|---|---|
| ESP Component Registry | `compote component upload` from a pushed release tag | GitHub Actions (`release.yml`) — the only mechanism |
| PlatformIO Registry | `pio pkg publish` from a pushed release tag | GitHub Actions (`release.yml`) — the only mechanism |
| Arduino Library Manager | indexes the pushed Git tag automatically (about one hour) | external service; not a publish step |

`scripts/publish.py` never uploads to the ESP Component Registry or the
PlatformIO Registry, and never creates the GitHub Release. The only
irreversible action it can perform is creating and pushing an explicitly
authorized release tag — and that tag is what triggers `release.yml`.

Development build releases (section 8) are a separate, GitHub-only category:
`build-release.yml` creates them from `PROG_BUILD` increments, and the
`.development` marker file keeps them out of the Arduino Library Registry.
They are never published to the three channels above.

## 3. Repository architecture

```
parserDSMR/
├── components/parserDSMR/     authoritative ESP-IDF component
│   ├── src/                   authoritative portable C sources (incl. dsmr_parser.c)
│   ├── include/               authoritative public headers (dsmr_parser.h)
│   ├── adapter/               authoritative ESP-IDF UART adapter
│   ├── idf_component.yml      ESP Component Registry manifest (version field)
│   ├── examples/              published example projects (reference ^version)
│   └── README.md              component README (also shipped in the PlatformIO package)
├── src/                       GENERATED Arduino-facing sources (never edit by hand)
├── library.properties         Arduino Library Manager manifest (version)
├── library.json               PlatformIO manifest (version)
├── examples/                  Arduino examples + ESP-IDF development wrappers
├── scripts/
│   ├── publish.py             this workflow's orchestrator
│   ├── build_release.py       development build releases (PROG_BUILD increments)
│   ├── generate-src.sh        regenerates src/ from the component
│   ├── package-platformio.sh  stages + packs the PlatformIO package
│   └── run-pio-tests.sh       PlatformIO build matrix + adapter + staged example
├── test/                      host tests, fixtures, PlatformIO test sources
├── .github/workflows/
│   ├── ci.yml                 continuous integration (never publishes)
│   ├── release.yml            the release pipeline (the sole publisher)
│   └── build-release.yml      GitHub-only development build releases
├── .development               empty marker file; present during development
├── testResults.md             test approach + latest recorded results
└── publish.md                 this document
```

## 4. Authoritative source files

The single source of truth for the parser implementation and for the version:

- Portable C sources: `components/parserDSMR/src/` (including `dsmr_parser.c`).
- Public headers: `components/parserDSMR/include/` (including `dsmr_parser.h`).
- ESP-IDF UART adapter: `components/parserDSMR/adapter/dsmr_uart_esp32.c`.
- Handwritten Arduino UART adapter: `src/dsmr_uart_arduino.cpp` and
  `src/dsmr_uart_arduino.h`.
- The official version: `PROG_VERSION` in `components/parserDSMR/src/dsmr_parser.c`.

These files are edited directly. Everything under `src/` that is generated is
derived from them (section 5).

## 5. Generated source files

`src/` holds the Arduino-facing copy of the portable core. It is regenerated
from the component by `scripts/generate-src.sh`:

```sh
./scripts/generate-src.sh
```

The generator copies the portable `.c`/`.h` files and the public
`dsmr_parser.h`, prefixing each with an "AUTO-GENERATED" banner. It preserves
the handwritten files `src/dsmr_uart_arduino.cpp`, `src/dsmr_uart_arduino.h`
and `src/parserDSMR.h`.

**Never edit a generated file in `src/` directly.** Edit the authoritative
source in `components/parserDSMR/` and regenerate. CI fails if `src/` is out
of date (see section 39).

## 6. Normal development workflow

This workflow publishes nothing and can be repeated indefinitely:

```
Modify source code or documentation
                |
                v
Create a GitHub Issue
                |
                v
Create a development branch
                |
                v
Implement changes
                |
                v
Run tests  (cd test/host && make run;  python3 scripts/publish.py --test)
                |
                v
Commit and push
                |
                v
Open a Pull Request
                |
                v
GitHub CI  (.github/workflows/ci.yml)
                |
                v
Review and approve
                |
                v
Merge into main
                |
                v
No publication
```

Merging into `main` runs CI but does **not** publish to a registry. Changing
`PROG_VERSION` by hand does **not** publish (section 17); a `PROG_BUILD`
increment that reaches `main` does create a GitHub build pre-release (section 8).

## 7. Semantic versioning

The official version is semantic `X.Y.Z` (for example `1.0.2`):

- `X` major — incompatible API changes.
- `Y` minor — backward-compatible functionality.
- `Z` patch — backward-compatible bug fixes.

The version is stored as `PROG_VERSION = "v1.0.2"` in `dsmr_parser.c` (with a
leading `v`) and mirrored, without the `v`, in every distribution manifest. An
official release tag is exactly `vX.Y.Z`. Only strict `vX.Y.Z` tags enter the
official publication pipeline; malformed tags (for example `V0.1.0`, `v1.0`,
`v1.0.2-rc1`) are rejected. Development build tags have the separate form
`vX.Y.Z-build-N` (section 8): `release.yml` recognises them and skips official
publication for them, and `build-release.yml` owns them.

`PROG_VERSION` is the single source of truth. Every other version field is
synchronized from it by `publish.py` (section 18).

## 8. Development build identification and GitHub build releases

Alongside the official release version there is a separate **development build
identifier**:

```c
static const char *PROG_VERSION = "v1.0.1";   // official release version
static const uint32_t PROG_BUILD = 0;          // development build identifier
```

`PROG_BUILD` exists only to tell apart development builds that share the same
official release version. It:

- is **not** interpreted as a release version and never appears in a
  distribution manifest;
- is exposed through the public accessor `dsmrParserBuildNumber()`;
- stays consistent across the generated sources, because it lives in
  `dsmr_parser.c` and is copied into `src/` by `generate-src.sh`;
- is incremented **by hand** during development. It is never modified
  automatically by a compilation, so builds stay reproducible.

Use it to record which development snapshot produced a log or a bug report.
Do not use it as a replacement for the release version.

### Build releases on main

When a `PROG_BUILD` increment reaches `main` — any push or merge that raises
the value in `components/parserDSMR/src/dsmr_parser.c` — the **Build release**
workflow (`.github/workflows/build-release.yml`, implemented by
`scripts/build_release.py`) creates one GitHub development build release per
increment:

| Field | Value | Example |
|---|---|---|
| Git tag | `vX.Y.Z-build-N` | `v1.0.1-build-1` |
| Release title | `vX.Y.Z - Build N` | `v1.0.1 - Build 1` |
| Release type | GitHub pre-release | never replaces the latest official release |

`N` is the new `PROG_BUILD` value, so `PROG_VERSION` + `PROG_BUILD` uniquely
identify the development build. Commits that do not change `PROG_BUILD`
create nothing, and a change of `PROG_VERSION` is never a build release
(version bumps belong to the official publication flow). The workflow is
idempotent: an existing build tag or release is never overwritten or moved,
only reported and skipped, so reruns are safe.

### Arduino Library Registry protection

The Arduino Library Manager indexes Git tags independently of the GitHub
workflows, so skipping `release.yml` is not enough to keep development builds
out of the Library Registry. These safeguards are enforced:

- An empty `.development` marker file is kept in the repository root during
  normal development and is committed.
- Every development build tag must point at a commit that contains this file.
  `build_release.py` verifies this on the tagged commit and aborts (no tag,
  no release) when it is missing.
- Incrementing `PROG_BUILD` never modifies the version field in
  `library.properties` or any other official package version metadata.
  `build_release.py` verifies at the build commit that `library.properties`,
  `library.json`, `idf_component.yml` and the example manifests all still
  match `PROG_VERSION`, and aborts on any drift.
- Version preparation (`publish.py --prepare` / `--version` with a new
  version) removes the `.development` file, so the official release tag is
  created on a commit without it; `--publish` refuses to tag while the marker
  is present and restores it after the tag push.

The marker is a documented Arduino mechanism (rule LS006): a library root
that contains `.development` is refused by the Arduino Library Manager index,
which is exactly what keeps development build tags out of it. Because
`arduino-lint` treats LS006 as an error, the CI lint step and `publish.py`
lint the library in full Library Manager update mode only on commits
**without** the marker (official state, e.g. the release preparation commit
and its merge); on commits **with** the marker (development state) the
Library Manager acceptance rules are relaxed
(`arduino-lint --library-manager false --compliance specification`) while
every other rule stays enforced.

### ESP-IDF and PlatformIO Registry protection

Development build tags never trigger publication to either registry:

- Only strict `vX.Y.Z` tags enter the official publication workflow.
  `release.yml` classifies every pushed tag with
  `scripts/build_release.py --classify`; development build tags are reported
  and every publication job is skipped, so a build tag never produces a
  failed official run and never reaches the ESP Component Registry or the
  PlatformIO Registry.
- Malformed tags — anything that is neither `vX.Y.Z` nor `vX.Y.Z-build-N` —
  are still rejected.
- Tags created by `build-release.yml` use the workflow's `GITHUB_TOKEN`,
  which does not re-trigger `release.yml` at all; the classification above is
  the second, independent line of defence.

### Cleanup of previous development builds

Cleanup happens only after a new official publication has completed
successfully:

- Version preparation resets `PROG_BUILD` to `0`, so the new official version
  starts a fresh build series.
- The new official release is created without a build suffix (the existing
  `release.yml` flow).
- After the official GitHub Release exists, the `cleanup-build-releases` job
  of `release.yml` deletes the development build releases **and** their Git
  tags whose base version is older than the new official version. Official
  releases and official tags are never deleted, and build releases of the new
  version are kept.
- If the official publication fails or remains incomplete, the cleanup job
  does not run and the existing development build releases and tags are
  preserved. The cleanup is idempotent and safe to rerun.

## 9. Required tools and dependencies

For the local test commands (`--test`, `--prepare`, `--package`):

| Tool | Used for | Notes |
|---|---|---|
| `git` | repository state, tags | required |
| `make` | host tests | required |
| `idf.py` | ESP-IDF builds | run in an ESP-IDF terminal |
| `arduino-cli` | Arduino example builds | required for Arduino tests |
| `arduino-lint` | Library Manager compliance lint | required for Arduino tests |
| `pio` (or `$PIO`) | PlatformIO matrix + packaging | `package-platformio.sh` defaults to `~/.venvs/parserdsr-pio/bin/pio` |
| `compote` | ESP component packing | run in an ESP-IDF terminal |
| `gh` | GitHub CLI | required for publication checks and the release workflow |

`publish.py` itself uses only the Python 3 standard library. A tool that is
missing is reported as `UNAVAILABLE` and never counts as a pass.

## 10. Required GitHub permissions

The repository owner must be able to:

- push release tags to `main`'s repository;
- read and re-run GitHub Actions workflow runs;
- read repository secrets and manage the `production` environment;
- create GitHub Releases (the workflow uses the built-in `GITHUB_TOKEN` with
  `contents: write`).

The `GITHUB_TOKEN` used by `release.yml` needs `contents: read` for checkout
and `contents: write` for the GitHub Release and cleanup jobs. The validation
job needs `checks: read` and `actions: read` to verify the CI results of the
tagged commit. `build-release.yml` needs `contents: write` to create
development build tags and releases with the built-in `GITHUB_TOKEN`.

## 11. Required GitHub Secrets

`release.yml` reads two secrets. **They are not configured yet** — this is an
outstanding prerequisite before the first automatic publication:

| Secret | Used by | How to obtain |
|---|---|---|
| `ESPIDF_COMPONENT_REGISTRY_TOKEN` | `compote config set --api-token` | Espressif Component Registry account → API token |
| `PLATFORMIO_AUTH_TOKEN` | `pio pkg publish` | PlatformIO account → auth token (`pio account` / platformio.org) |

Configure them in **Settings → Secrets and variables → Actions**:

```sh
gh secret set ESPIDF_COMPONENT_REGISTRY_TOKEN
gh secret set PLATFORMIO_AUTH_TOKEN
```

(The commands prompt for the value securely; the value is never printed.)

`publish.py --publish` verifies that both secrets exist before it will create a
tag. **Until they are set, automatic publication to either registry is not
operational.** The repository owner currently has a working authenticated
PlatformIO CLI session, but the `PLATFORMIO_AUTH_TOKEN` required by GitHub
Actions has not been obtained yet. Do not treat PlatformIO auto-publication as
working until the secret is configured and a publication has been verified.

Credential names were verified against the tools: `compote` authenticates with
`compote config set --api-token <token>`, and PlatformIO Core reads
`PLATFORMIO_AUTH_TOKEN` from the environment. Secrets are never printed, logged
or committed.

## 12. GitHub Environment configuration

The two publish jobs run behind the `production` environment:

```yaml
environment: production
```

**Declaring the environment does not by itself require approval.** To enforce a
human gate, configure required reviewers:

1. Open **Settings → Environments** in the repository.
2. Select `production` (create it if missing).
3. Enable **Required reviewers** and add yourself (or a team).
4. Save.

Now every run that reaches a `production` job waits for approval.

Two cautions:

- Do **not** rely on environment approval as the only authorization. The Arduino
  Library Manager can index the pushed tag before the publish jobs are approved
  or finished. The real authorization gate is the explicit `PUBLISH X.Y.Z`
  confirmation in `publish.py --publish`.
- `can_admins_bypass` defaults to true; review it if you want approvals to be
  unavoidable.

## 13. Complete command-line reference for `publish.py`

Run `python3 scripts/publish.py` (or `--help`) at any time for the built-in
help, which lists every command, its side effects, the prerequisites and the
recommended order.

### Command reference table

| Command | Purpose | Modifies files | Runs tests | Creates packages | Accesses GitHub | Initiates publication |
|---|---|---|---|---|---|---|
| *(none)* | Show help | no | no | no | no | no |
| `--status` | Status report | no | no | no | read | no |
| `--check` | Readiness verification | no | no | no (temp only) | read | no |
| `--sync` | Sync fields to `PROG_VERSION` | version files | no | no | no | no |
| `--version X.Y.Z` | Sync fields to a version | version files | no | no | no | no |
| `--test` | Full test suite | `testResults.md` | yes | no | no | no |
| `--package` | Build + validate packages | `dist/` (ignored) | no | yes | no | no |
| `--prepare X.Y.Z` | Full preparation | version files, `testResults.md`, `dist/`; removes `.development`, resets `PROG_BUILD` | yes | yes | no | no |
| `--publish` | Authorize + push the tag | the tag, then the `.development` restore | no | validate only | push tag + main | **yes** |
| `--publish --dry-run` | Preflight, no side effects | no | no | validate only | read | no |
| `--resume X.Y.Z` | Recover a failed release | nothing | no | no | re-run failed jobs | recovery |

Each command is detailed in sections 14–27 and 34.

## 14. Running without parameters

```sh
python3 scripts/publish.py
```

Displays the comprehensive help and changes nothing. It does not modify files,
change versions, run tests, build packages, create tags, push, or publish. The
same output is available via `--help`.

## 15. Checking repository status

```sh
python3 scripts/publish.py --status
```

A read-only report: current branch and commit, working-tree state, local vs
remote `main`, every version field and its consistency, the latest local and
remote release tags, the latest published version per registry, tool
availability, publication prerequisites, and the latest CI status.

It clearly distinguishes confirmed information from `UNAVAILABLE`. An
unavailable registry is **not** proof that a version is absent. Secrets and
tokens are never displayed.

## 16. Checking version consistency

```sh
python3 scripts/publish.py --check
```

Read-only verification of everything a release depends on: version consistency,
semantic-version validity, generated-source consistency (re-checked in a
temporary copy), required manifests/sources/headers/examples/license,
distribution configuration, tools, Git state, tag availability and publication
conflicts. Each check reports `PASS`, `FAIL` or `UNAVAILABLE`. A mandatory
check that fails returns a non-zero exit status. Nothing is published and no
tracked file is modified.

## 17. Manually changing `PROG_VERSION`

You may edit `PROG_VERSION` in `components/parserDSMR/src/dsmr_parser.c` by
hand. This never triggers a publication. After a manual change, the other
version fields will disagree; repair them with:

```sh
python3 scripts/publish.py --sync
```

`--sync` reads the current `PROG_VERSION` and synchronizes every other field
to it (section 18). CI keeps detecting inconsistencies and points you to
`--sync`.

## 18. Synchronizing version fields

Two commands synchronize the version fields:

```sh
python3 scripts/publish.py --sync          # use the current PROG_VERSION
python3 scripts/publish.py --version 1.0.2 # use an explicit version
```

Both update, where applicable: `PROG_VERSION`, `components/parserDSMR/idf_component.yml`,
`library.properties`, `library.json`, the ESP-IDF example manifests, the
generated sources, and the documentation install lines (`parserDSMR^X.Y.Z`).
They regenerate `src/` and display a summary of every changed file.

`--version` works even when `PROG_VERSION` already contains the requested
version but another field does not — it repairs the inconsistency instead of
rejecting it. It rejects invalid semantic versions and refuses downgrades. It
never overwrites an existing published release and never creates a tag or
publishes.

After synchronizing, commit the result through the normal workflow.

## 19. Preparing a new version

```sh
python3 scripts/publish.py --prepare 1.0.2
```

Runs the complete preparation sequence and stops at the first failure:

1. Validates the requested version.
2. Checks for existing release tags and published versions.
3. Synchronizes all version fields.
4. Regenerates the shared sources.
5. Executes all mandatory tests.
6. Generates the test report (`testResults.md`).
7. Generates the clean distribution packages.
8. Validates the package contents.
9. Displays a preparation summary.
10. Displays the review/commit/merge instructions.

`--prepare` never creates or pushes a tag and never publishes.

## 20. Executing all tests

```sh
python3 scripts/publish.py --test
```

Runs the complete verification and compilation suite without reducing coverage:

- **Host tests** — `cd test/host && make run` (framing, CRC, OBIS decoding,
  profiles, M-Bus, regression).
- **ESP-IDF** — root project, stored-telegram example, live-UART example for
  ESP32-S3.
- **Arduino** — ESP32, ESP32-S3 and ESP8266 compilation of `BasicParser`,
  `AdvancedParser` and `P1Reader`, plus `arduino-lint --library-manager update
  --compliance strict`. The mode is `update`, not `submit`, because parserDSMR
  is already registered in the Library Manager index; `submit` is only for
  first-time registration and fails with LP017 once the name is in the index.
- **PlatformIO** — ESP32/ESP32-S3/ESP8266 with Arduino, ESP32/ESP32-S3 with
  ESP-IDF, the ESP-IDF UART adapter availability, and the standalone packaged
  example.

A mandatory test that cannot run (missing tool or framework) is reported as
`UNAVAILABLE` and is **not** counted as a pass. The overall result is `PASS`
only if every suite passes; otherwise `FAIL` or `INCOMPLETE`.

## 21. Understanding `testResults.md`

`--test` and `--prepare` update the managed block in `testResults.md` between
the `RELEASE-RESULTS:BEGIN` and `RELEASE-RESULTS:END` markers. The block
records: the tested version, the tested commit, the date and time, the
toolchain versions, each suite's result, and the overall result. The file also
documents the testing approach and fixtures. Do not edit the managed block by
hand; it is regenerated.

## 22. Generating distribution packages

```sh
python3 scripts/publish.py --package
```

Generates the clean distribution packages using the existing mechanisms and
validates them before reporting success. The PlatformIO package is created with
`scripts/package-platformio.sh` (never `pio pkg pack` against the repository
root). The result lands in `dist/platformio/parserDSMR-X.Y.Z.tar.gz`, which is
git-ignored. Each package's location, version, size and validation result are
displayed. Nothing is published.

## 23. Validating package contents

The PlatformIO package must contain only the distribution files:
`library.json`, the portable parser sources, the public headers, the Arduino
UART adapter, the guarded ESP-IDF UART adapter (`src/espidf/`), the PlatformIO
examples, `README.md` and `LICENSE`.

It must exclude: old distribution packages, nested archives, Git metadata,
GitHub workflows, internal development documentation, temporary files,
`.DS_Store`, build directories, local toolchain configuration, authentication
information and duplicate source trees. `publish.py --package` and the CI
`platformio` job both enforce this; a package that fails validation is reported
as `FAIL`.

## 24. Reviewing and committing release preparation changes

After `--prepare`, review what changed:

```sh
git diff
```

Expect changes to the version fields, the regenerated `src/`, `testResults.md`
and the documentation install lines. Commit and push through the normal GitHub
workflow, open a pull request, review it, and merge it into `main`. Wait for
CI to pass on the merged commit before publishing.

## 25. Verifying GitHub CI results

Before publishing, confirm CI is green for the exact commit you will tag:

```sh
python3 scripts/publish.py --status      # shows the latest CI on main
```

The release pipeline re-verifies this itself: `release.yml` checks that all
required CI checks (`Host tests`, `Version consistency`,
`ESP-IDF builds (ESP32-S3)`, `Arduino builds and lint`, `PlatformIO matrix`)
completed successfully **for the exact tagged commit**, and re-runs the host
tests. It will not rely on a CI result from a different commit.

## 26. Performing a publication dry run

```sh
python3 scripts/publish.py --publish --dry-run
```

Runs the full publication preflight and shows exactly what a real publication
would do, without any side effect: no tag, no push, no package upload, no
GitHub Release, no tracked-file modification. Use it to confirm readiness.

## 27. Explicitly authorizing publication

```sh
python3 scripts/publish.py --publish
```

This is the only normal command that can start a release. Before any
irreversible action it verifies every prerequisite (section 28 list), displays
a publication summary, explains that pushing the tag makes the version eligible
for Arduino indexing, and then requires an explicit confirmation:

```
You are about to publish parserDSMR version 1.0.2.

This will push Git tag v1.0.2 to GitHub and initiate
publication to the supported distribution channels.

Type PUBLISH 1.0.2 to continue:
```

A bare Enter — or anything other than the exact `PUBLISH X.Y.Z` — cancels. The
default response is cancellation. There is no undocumented option that bypasses
these checks or the confirmation.

After confirmation, `publish.py`:

1. re-verifies that the `.development` marker is absent (version preparation
   removed it; the official tag must never point at a commit containing it);
2. creates the release tag for the verified commit;
3. pushes that specific tag;
4. restores the empty `.development` marker and pushes `main`, returning the
   repository to its normal development state — a failed restore is reported
   loudly but does not stop the publication, which is already under way;
5. lets GitHub Actions perform the actual publication;
6. displays the GitHub Actions URL and the monitoring instructions.

### Publication prerequisites checked by `--publish`

- The repository is on `main`.
- The working tree is clean.
- Local `main` matches remote `main`.
- All version fields are synchronized.
- Generated sources are consistent.
- The `.development` marker is absent (version preparation removed it).
- The version is a valid semantic version.
- The release tag does not exist locally or remotely.
- The version has not already been published.
- All mandatory tests passed for the exact commit (via CI).
- The required GitHub CI checks passed for the exact commit.
- Distribution packages were generated and validated.
- The publication credentials are configured.
- The release workflow is available and the `production` environment is
  protected.

If any prerequisite cannot be verified, publication aborts with an explanation
of what to do. Preflight never modifies tracked files — in particular it does
not rewrite `testResults.md`, so the working tree stays clean.

## 28. Creating and pushing release tags

`publish.py --publish` creates the tag `vX.Y.Z` for the verified commit and
pushes that tag, then pushes the `.development` marker restore commit to
`main`. It never force-pushes, never modifies or deletes an existing tag, and
never creates a different commit under an existing tag. The pushed tag
triggers `release.yml`, which is the sole publisher to the package registries.

Development build tags (`vX.Y.Z-build-N`) are created exclusively by
`build-release.yml` from `PROG_BUILD` increments (section 8). `release.yml`
recognises them and skips official publication for them, and — after a
successful official publication — deletes the build releases and tags of
older versions.

## 29. Monitoring GitHub Actions

After the tag is pushed:

```sh
gh run list --workflow release.yml --limit 1
gh run watch
```

or open
`https://github.com/mrWheel/parserDSMR/actions/workflows/release.yml`.

The `report` job summarises the per-channel status at the end of the run.

## 30. Espressif publication

The `publish-espidf` job runs in the `espressif/idf:v6.0.2` container behind the
`production` environment. It first determines the publication state by querying
the registry API:

- **NOT_PUBLISHED** — it packs with `compote component pack` and uploads with
  `compote component upload --namespace mrwheel`.
- **ALREADY_PUBLISHED_AND_VERIFIED** — the version already exists under
  `mrwheel/parserdsmr`, is not yanked, and its repository matches; it is skipped,
  never overwritten.
- **CONFLICT** — the version exists but is yanked or points at a different
  repository; the job aborts for manual investigation.
- **UNKNOWN** — the registry is unreachable; the job aborts rather than guess.

A missing `ESPIDF_COMPONENT_REGISTRY_TOKEN` secret aborts the job with a clear
diagnostic. The credential is never printed.

## 31. Arduino Library Manager indexing

Arduino is not a publish step. Once the tag is pushed, the Library Manager
indexer scans tags (about hourly) and picks up the new version automatically,
provided the tagged commit contains the complete library and passes
`arduino-lint --library-manager submit --compliance strict`. Verify with:

```sh
arduino-cli lib search parserDSMR
```

Because indexing happens independently of the publish jobs, it can complete
before or after them. Report and verify it separately.

As an additional safeguard, development build tags only ever exist on commits
that carry the empty `.development` marker file, and official tags never do
(section 8). This keeps development builds out of the Arduino Library Registry.

## 32. PlatformIO publication

The `publish-platformio` job installs PlatformIO, determines the state via
`pio pkg search parserDSMR`, and then:

- **NOT_PUBLISHED** — runs `scripts/package-platformio.sh`, validates the
  generated tarball, and publishes it with `pio pkg publish` (the exact
  `parserDSMR-X.Y.Z.tar.gz`, never a glob).
- **ALREADY_PUBLISHED_AND_VERIFIED** — the target version is the current
  PlatformIO release; it is skipped, never overwritten.
- **UNKNOWN** — the registry could not be queried; the job aborts.

PlatformIO never allows a published name/version combination to be reused, so a
version is never silently replaced. A missing `PLATFORMIO_AUTH_TOKEN` secret
aborts the job with a clear diagnostic. **This token is an outstanding
prerequisite** (section 11); until it is configured, automatic PlatformIO
publication is not operational.

## 33. Verifying public availability

A workflow `success` means the upload was **accepted**; the package may still
take a moment to become publicly available. Verify each channel separately:

- **ESP Component Registry:** the component page shows the new version.
- **PlatformIO Registry:** `pio pkg search parserDSMR` or the registry page
  shows it; install it into a clean project.
- **Arduino Library Manager:** `arduino-cli lib search parserDSMR` shows it
  (about an hour after the tag).

Distinguish: publication *accepted* (workflow succeeded), publication
*processed* (registry registered it), and package *publicly available* (install
/ search finds it).

## 34. Recovering from partially failed publications

Publication to three channels is not atomic. One channel may succeed while
another fails. `release.yml` is designed for safe retries:

- Each publish job determines its own state first and skips an already
  published, verified version, so a re-run never duplicates a successful step.
- Concurrency is serialised per tag, so retries cannot collide.
- The GitHub Release is created only after both registry publishes succeed.

To recover, inspect the failed release:

```sh
python3 scripts/publish.py --resume 1.0.1
```

`--resume` inspects the existing tag and the associated workflow run, reports
the status of each channel, and — after an explicit `RESUME X.Y.Z`
confirmation — re-runs only the **failed** jobs of that same run, against the
same tagged commit. It never re-tags, never creates a different commit under an
existing tag, never deletes or recreates a tag, and never republishes a version
that is already published. If a published version cannot be reliably associated
with the expected release, it stops and requires manual investigation instead of
treating an unrelated version as successful.

**Worked example — the real `v1.0.1` situation.** The `v1.0.1` release run
failed because the registry secrets were not configured: the ESP Component
Registry never received `1.0.1`, while `1.0.1` was published to PlatformIO
manually. With the secrets now configured, recovering `v1.0.1` works as follows:

- `publish-espidf` sees `1.0.1` is **NOT_PUBLISHED** → packs and uploads it.
- `publish-platformio` sees `1.0.1` is **ALREADY_PUBLISHED_AND_VERIFIED** →
  skips it (does not overwrite).
- Once both succeed, the `github-release` job creates the GitHub Release.

Do not re-tag `v1.0.1` and do not publish a version that already exists on a
channel.

## 35. Handling existing tags and versions

- A tag that already exists locally or remotely blocks `--version`, `--prepare`
  and `--publish` for that version.
- A version already published on a channel blocks preparation for that version.
- Existing tags are never modified, deleted or force-pushed.
- Existing published packages are never overwritten, deleted or silently
  replaced.

If you need to correct a released version, publish a **new** version instead of
reusing an old tag or version.

## 36. Troubleshooting missing credentials

- `--publish` aborts with "Publication credentials configured: FAIL" → set the
  secrets (section 11): `gh secret set ESPIDF_COMPONENT_REGISTRY_TOKEN` and
  `gh secret set PLATFORMIO_AUTH_TOKEN`.
- A publish job fails with "the ... secret is not set" → the same; the secret
  must exist before the tag is pushed.
- `--publish` aborts with "Production environment protected: FAIL" → configure
  required reviewers on the `production` environment (section 12).
- `gh` is not authenticated → run `gh auth login` with `repo` and `workflow`
  scopes.

## 37. Troubleshooting failed tests

- `--test` reports `INCOMPLETE` → a required tool is `UNAVAILABLE`. Install the
  missing tool (section 9) or run in the correct terminal (for example an
  ESP-IDF terminal for `idf.py` and `compote`), then re-run.
- A suite reports `FAIL` → read the detail line, fix the underlying build or
  test failure, and re-run. Do not publish until the overall result is `PASS`.
- Host tests print `N checks, M failures` → `M` must be `0`.

## 38. Troubleshooting version inconsistencies

- `--check` reports "Version consistency: FAIL" → run `python3 scripts/publish.py
  --sync` (or `--version X.Y.Z`), then commit.
- CI "Version consistency" fails → the same; the CI diagnostic names the
  command.
- After manually editing `PROG_VERSION`, always run `--sync` (section 17).

## 39. Troubleshooting generated source inconsistencies

- `--check` reports "Generated sources: FAIL" or CI reports "src/ is out of
  date" → run `python3 scripts/publish.py --sync` (which regenerates `src/`) or
  `./scripts/generate-src.sh`, then commit the regenerated `src/`.
- Never hand-edit a generated file in `src/`; edit the authoritative source in
  `components/parserDSMR/` and regenerate.

## 40. Complete practical examples

### Example A — a normal development cycle (no publication)

```sh
# 1. Make your change in components/parserDSMR/ (or docs/examples).
# 2. Verify locally.
cd test/host && make run && cd ../..
python3 scripts/publish.py --check

# 3. Branch, commit, push, open a PR, review, merge into main.
git switch -c issue14-fix-something
git commit -am "Fix something"
git push -u origin issue14-fix-something
gh pr create --fill
# ... review, then merge ...

# 4. Nothing was published. Merging to main only runs CI.
```

### Example B — publishing a new patch release (1.0.2)

```sh
# 0. Inspect the current state.
python3 scripts/publish.py --status

# 1. Prepare 1.0.2: sync, test, package, validate.
python3 scripts/publish.py --prepare 1.0.2

# 2. Review, commit and merge through the normal workflow.
git diff
git add -A
git commit -m "Prepare release v1.0.2"
git push -u origin issue12-release-1.0.2
gh pr create --fill
# ... review, merge into main, wait for CI ...
git switch main && git pull

# 3. Dry run, then publish for real.
python3 scripts/publish.py --publish --dry-run
python3 scripts/publish.py --publish        # type: PUBLISH 1.0.2

# 4. Monitor and verify.
gh run watch
python3 scripts/publish.py --status
arduino-cli lib search parserDSMR           # about an hour after the tag
```

### Example C — recovering a partially failed publication (1.0.1)

```sh
# The v1.0.1 tag exists; its release run failed (secrets were missing).
# ESP never got 1.0.1; PlatformIO already has 1.0.1 (published manually).

# 1. Inspect and safely continue. After configuring the secrets and protecting
#    the environment, resume the failed jobs of the existing run:
python3 scripts/publish.py --resume 1.0.1   # type: RESUME 1.0.1

#    This re-runs only the failed jobs against the same tagged commit:
#    - publish-espidf uploads 1.0.1 (it was NOT_PUBLISHED).
#    - publish-platformio skips 1.0.1 (ALREADY_PUBLISHED_AND_VERIFIED).
#    - github-release then creates the Release once both succeed.

# 2. Verify each channel (section 33). Do NOT re-tag or republish 1.0.1.
```

---

*End of the authoritative publishing guide. For the live command list at any
time, run `python3 scripts/publish.py`.*