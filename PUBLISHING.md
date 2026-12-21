<!--
 fileVersion: [9] 21-12-2026 - 15:58

 PUBLISHING.md - how to publish a component to the ESP Component Registry.
 Copyright (C) 2026 Willem Aandewiel (mrWheel)
 SPDX-License-Identifier: GPL-3.0-or-later
-->

# Publishing parserDSMR

This document covers all three distribution channels: the ESP Component
Registry (below), the Arduino Library Manager and the PlatformIO Registry
(sections further down). They share one authoritative parser source and
one version number.

The repository and local ESP-IDF app are named `parserDSMR`. The registry
component is named `parserDSMR` in the namespace `mrwheel`. The component
directory `components/parserDSMR/` is self-contained: manifest, CMake
registration, public headers, C sources, registry README, LICENSE
(GPL-3.0-or-later) and the two example projects. The root app and the root
`examples/` folders are for local development in VS Code.

## Release checklist

- `version` in `components/parserDSMR/idf_component.yml` equals
  `PROG_VERSION` in `components/parserDSMR/src/dsmr_parser.c` (without the
  leading `v`). The example manifests reference the same version through
  `mrwheel/parserDSMR: "^<version>"`.
- `repository` and `repository_info.path` point at the public repository
  and at `components/parserDSMR` inside it.
- The host tests (`cd test/host && make run`) and both example programs
  build before every release.
- `library.properties` and `library.json` carry the same version. The
  simplest way to keep every field in sync is
  `python3 scripts/release.py X.Y.Z`; it updates all version fields from
  `PROG_VERSION`, bumps the edited file headers, regenerates `src/` and
  verifies the result.
- The CI workflow (`.github/workflows/ci.yml`) is green: host tests,
  version consistency, ESP-IDF builds, the Arduino example matrix plus
  Library Manager lint, and the PlatformIO build matrix.
- The namespace `mrwheel` belongs to your publishing account.

## Local verification before a release

The exact commands the CI workflow runs, for reproducing the complete
validation locally:

```sh
# Host tests
cd test/host && make run && cd ../..

# ESP-IDF builds: root project + both example wrappers
idf.py set-target esp32s3 && idf.py build
cd examples/live_uart && idf.py set-target esp32s3 && idf.py build && cd ../..
cd examples/stored_telegram && idf.py set-target esp32s3 && idf.py build && cd ../..
cd ../..

# Arduino examples. The ESP8266 core is not in the default Arduino index;
# add its community index URL once per machine.
arduino-cli config add board_manager.additional_urls https://arduino.esp8266.com/stable/package_esp8266com_index.json
arduino-cli core update-index
arduino-cli core install esp32:esp32 esp8266:esp8266
for board in esp32:esp32:esp32 esp32:esp32:esp32s3 esp8266:esp8266:nodemcuv2; do
  for example in BasicParser P1Reader AdvancedParser; do
    arduino-cli compile --fqbn "$board" --library . "examples/$example/$example.ino"
  done
done

# Arduino Library Manager lint
arduino-lint --library-manager submit --compliance strict

# PlatformIO build matrix, adapter test and staged example
./scripts/run-pio-tests.sh
```

## Package locally

Open an ESP-IDF terminal in the repository root, then run:

```sh
cd components/parserDSMR
compote component pack --name parserDSMR
```

Inspect the generated archive in `dist/` (it holds `src/`, `include/`,
`adapter/`, `examples/`, the manifest, the README and the LICENSE, and
nothing else). `dist/` is git-ignored.

## Upload and install

After signing in to the Registry and configuring a publishing profile,
validate first with a dry run from the same component directory:

```sh
compote component upload --name parserDSMR --namespace mrwheel --dry-run
```

Then upload for real:

```sh
compote component upload --name parserDSMR --namespace mrwheel
```

To install the released component from another ESP-IDF project, run:

```sh
idf.py add-dependency "mrwheel/parserDSMR^1.0.1"
```

Use the actual namespace and release version. Keep Registry credentials
outside the project and its archives.

## Preparing and publishing a release

`scripts/release.py` is the single release tool. It synchronises the version
across all three distributions, runs the full verification suite, records the
results in `testResults.md` (one chapter per distribution) and — with
`--publish` — publishes to all three channels:

```sh
# Prepare: sync the version, run all tests, record the results
python3 scripts/release.py 1.1.0

# After committing the result, publish to all three channels
python3 scripts/release.py 1.1.0 --publish
```

It validates the version, refuses a version that is not greater than the
current one, synchronises `PROG_VERSION`, the component manifest,
`library.properties`, `library.json`, both example manifests and the
documentation install lines, bumps the edited file headers and regenerates
`src/`. Without `--publish` it changes the version files and `testResults.md`
only; `--publish` additionally uploads to the ESP Component Registry and the
PlatformIO Registry, creates and pushes the `v1.1.0` tag (which the Arduino
Library Manager indexes automatically) and creates the GitHub Release.

## PlatformIO package

Stage and pack the PlatformIO library from the repository root:

```sh
./scripts/package-platformio.sh
```

The script regenerates `src/`, assembles a clean, self-contained package
directory outside the repository tree (so `arduino-lint` never sees its
`.ino` examples) and packs it with `pio pkg pack` into
`dist/platformio/parserDSMR-<version>.tar.gz`. The ESP-IDF UART adapter
ships as a guarded copy under `src/espidf/` so the PlatformIO ESP-IDF
framework build includes it while Arduino builds skip it; the Arduino
adapter is guarded the other way around. Verify the package with the
PlatformIO matrix in `.github/workflows/ci.yml`, then publish from the
repository root:

```sh
pio pkg publish dist/platformio/parserDSMR-<version>.tar.gz --no-interactive
```

`pio account login` configures the credentials once; CI uses the
`PLATFORMIO_AUTH_TOKEN` secret. PlatformIO never allows a published
name/version combination to be reused, so the version must be new.

## Arduino Library Manager

The repository root is the Arduino library. Initial registration is a
one-time pull request against
[arduino/library-registry](https://github.com/arduino/library-registry)
that adds `https://github.com/mrWheel/parserDSMR` to `repositories.txt`;
the ArduinoBot re-runs the checks when it is mentioned in the PR. Before
submitting, the tagged commit must contain the complete library
(`library.properties`, `keywords.txt`, `src/`, examples, `LICENSE`) and
pass `arduino-lint --library-manager submit --compliance strict`.

After registration no further registration is needed: the indexer scans
tags hourly and picks up new compliant releases automatically. Bump the
`version` in `library.properties` (via `scripts/release.py`), tag and push;
the new version appears in the Library Manager within about an hour.
Verify it with `arduino-cli lib search parserDSMR` or on the library's page
in the Arduino library reference.

## Automated releases (GitHub Actions)

`.github/workflows/release.yml` runs on a pushed `v*` tag: it validates
that the tag matches every version field and that the host tests pass,
then publishes to the ESP Component Registry (`compote`, secret
`ESPIDF_COMPONENT_REGISTRY_TOKEN`) and to the PlatformIO Registry
(`pio pkg publish`, secret `PLATFORMIO_AUTH_TOKEN`), and finally creates
the GitHub Release. The two publish jobs use the `production` environment,
which must not have required reviewers or a wait timer. The exact
version-specific confirmation in `scripts/publish.py` is the only manual
approval gate; after that confirmation the workflow continues automatically.

Arduino Library Manager is not a publish step: it indexes the tag
automatically. Publication to the three channels is not atomic — one
channel may become available before the others. Do not report a release as
fully published until each channel has been verified:

- ESP Component Registry: the component page shows the new version.
- PlatformIO Registry: `pio pkg search parserDSMR` or the registry page
  shows the new version; install it into a clean project.
- Arduino Library Manager: `arduino-cli lib search parserDSMR` shows the
  new version (about an hour after the tag).

If one channel fails, recover it from the same tagged commit and the same
generated package; do not re-tag or re-publish a version that already
exists on a channel.

## Examples

`examples/live_uart` and `examples/stored_telegram` inside the component
are standalone ESP-IDF projects; their `main/idf_component.yml` resolves
`mrwheel/parserDSMR` from the registry, so they can only be built after the
component is published. The Registry detects them automatically. During
development use the wrappers in the root `examples/` directory: they build
the same `app_main.c` files against the local checkout.

[Espressif publishing documentation](https://docs.espressif.com/projects/idf-component-manager/en/latest/publish/how_to_upload_component.html)
