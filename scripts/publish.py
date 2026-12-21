#!/usr/bin/env python3
# parserDSMR - publishing workflow orchestrator
# Date: 2026-12-21 · Build: 4
#
# One program that prepares, verifies and explicitly authorises the
# publication of parserDSMR to its three distribution channels:
#
#   - ESP Component Registry   (published by GitHub Actions, not here)
#   - Arduino Library Manager  (indexes the pushed Git tag automatically)
#   - PlatformIO Registry      (published by GitHub Actions, not here)
#
# This program never uploads a package to the ESP Component Registry or the
# PlatformIO Registry and never creates the GitHub Release. GitHub Actions
# (.github/workflows/release.yml via the shared publish-pipeline.yml) is the
# sole publisher to those two registries. The only irreversible action this
# program can perform is creating and pushing an explicitly authorised release
# tag; that tag is what triggers the release workflow.
#
# RECOVERY
#   --resume X.Y.Z inspects a partially published official release and, after
#   the exact RESUME X.Y.Z confirmation, dispatches the recovery workflow
#   (.github/workflows/recover-release.yml). Recovery runs the current,
#   corrected publication logic against the exact source of the release tag,
#   publishes only confirmed-missing package versions, preserves the release
#   tag and any existing GitHub Release, and then continues automatically after
#   the exact local confirmation. --resume X.Y.Z --dry-run is a strictly read-only
#   inspection that prints the full recovery plan. See publish.md (Recovery).
#
# The version source of truth is PROG_VERSION in
# components/parserDSMR/src/dsmr_parser.c. Every other release version field
# (component manifest, library.properties, library.json, example manifests and
# the documentation install lines) is synchronised from it. Version
# preparation resets PROG_BUILD (the development build counter in the same
# file) to 0 and removes the empty .development marker file from the
# repository root, so the official release tag never points at a commit
# containing it (Arduino Library Registry protection). --publish refuses to
# tag while the marker is present and restores it after the tag push. A
# PROG_BUILD increment that reaches main creates a GitHub development build
# pre-release through scripts/build_release.py and the Build release workflow;
# that never publishes to a package registry.
#
# Run this in a terminal where idf.py, arduino-cli, arduino-lint and PlatformIO
# (pio, or set $PIO) are on PATH for the test commands. Publication additionally
# needs gh (GitHub CLI) authenticated with push rights and repository admin
# rights for the secret checks.
#
# SAFETY MODEL
#   - No command publishes. Only --publish can start a release, and only after
#     every prerequisite passes and the owner types the exact confirmation.
#   - Normal development (commits, pushes, PRs, merges, PROG_VERSION edits)
#     never triggers a registry publication. A PROG_BUILD increment that
#     reaches main creates a GitHub development build pre-release only
#     (scripts/build_release.py + the Build release workflow), never a
#     package registry publication.
#   - The empty .development marker file at the repository root marks
#     development state. Version preparation removes it and --publish
#     verifies its absence before tagging, then restores it after the tag
#     push (Arduino Library Registry protection).
#   - Existing tags and already published versions are never overwritten.
#
# See publish.md in the repository root for the complete guide.

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parent.parent
AMSTERDAM = ZoneInfo("Europe/Amsterdam")

# A release version is exactly X.Y.Z with no leading zeros and no suffix.
SEMVER_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
# A release tag is exactly vX.Y.Z.
TAG_RE = re.compile(r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")

PARSER_C = REPO / "components/parserDSMR/src/dsmr_parser.c"
PARSER_H = REPO / "components/parserDSMR/include/dsmr_parser.h"
COMPONENT_DIR = REPO / "components/parserDSMR"
COMPONENT_MANIFEST = COMPONENT_DIR / "idf_component.yml"
LIBRARY_PROPERTIES = REPO / "library.properties"
LIBRARY_JSON = REPO / "library.json"
TEST_RESULTS = REPO / "testResults.md"
DEVELOPMENT_MARKER = REPO / ".development"
GENERATE_SRC = REPO / "scripts/generate-src.sh"
PACKAGE_PIO = REPO / "scripts/package-platformio.sh"
RUN_PIO_TESTS = REPO / "scripts/run-pio-tests.sh"
DIST_DIR = REPO / "dist"

EXAMPLE_MANIFESTS = sorted(COMPONENT_DIR.glob("examples/*/main/idf_component.yml"))
DOC_FILES = [
    REPO / "README.md",
    COMPONENT_DIR / "README.md",
    REPO / "publish.md",
]

ESP_NAMESPACE = "mrwheel"
ESP_COMPONENT = "parserdsmr"          # registry slug is lower-case
PIO_PACKAGE = "mrwheel/parserDSMR"
ESP_API_URL = "https://components.espressif.com/api/components/%s/%s" % (ESP_NAMESPACE, ESP_COMPONENT)

# The authoritative Arduino Library Manager index. The local arduino-cli cache
# can be stale, so an absence found locally is cross-checked against this
# index before it is reported as "not indexed".
ARDUINO_INDEX_URL = "https://downloads.arduino.cc/libraries/library_index.json"

# The recovery workflow dispatched by --resume (repository root, on main).
RECOVERY_WORKFLOW = "recover-release.yml"
ACTIONS_RUNS_URL = "https://github.com/mrWheel/parserDSMR/actions/runs/"

RESULTS_BEGIN = "<!-- RELEASE-RESULTS:BEGIN - auto-generated by scripts/publish.py; do not edit by hand -->"
RESULTS_END = "<!-- RELEASE-RESULTS:END -->"
# The previous orchestrator wrote its own marker; accept it so the block can be
# migrated once instead of leaving two competing result sections behind.
LEGACY_RESULTS_BEGIN = "<!-- RELEASE-RESULTS:BEGIN - auto-generated by scripts/release.py; do not edit by hand -->"

# The CI jobs that must be green for the exact commit being published.
REQUIRED_CI_CHECKS = [
    "Host tests",
    "Version consistency",
    "ESP-IDF builds (ESP32-S3)",
    "Arduino builds and lint",
    "PlatformIO matrix",
]

# Secrets the release workflow needs. Names only; values are never read here.
REQUIRED_SECRETS = ["ESPIDF_COMPONENT_REGISTRY_TOKEN", "PLATFORMIO_AUTH_TOKEN"]


# ---------------------------------------------------------------------------
# Patchable primitives (tests replace these; production uses the real ones)
# ---------------------------------------------------------------------------

def run_command(command, cwd=None, env=None):
    """Run a command and return (returncode, combined output). Never raises."""
    merged = dict(os.environ)
    if env:
        merged.update(env)
    try:
        proc = subprocess.run(
            command, cwd=str(cwd) if cwd else None, env=merged,
            capture_output=True, text=True,
        )
    except FileNotFoundError:
        return 127, "command not found: %s\n" % command[0]
    except OSError as exc:
        return 127, "could not run %s: %s\n" % (command[0], exc)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def http_get_json(url, timeout=20):
    """GET a URL and parse JSON. Returns (ok, data_or_error)."""
    request = urllib.request.Request(url, headers={"User-Agent": "parserDSMR-publish"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return True, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return False, "HTTP %d" % exc.code
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return False, str(exc)


def tool_path(name):
    """Return the path to an executable on PATH, or None."""
    return shutil.which(name)


def now():
    """Return (ISO date, 'DD-MM-YYYY - HH:MM') in Europe/Amsterdam."""
    moment = datetime.now(AMSTERDAM)
    return moment.strftime("%Y-%m-%d"), moment.strftime("%d-%m-%Y - %H:%M")


def info(message):
    print(message, flush=True)


def die(message, code=1):
    print("error: %s" % message, file=sys.stderr, flush=True)
    sys.exit(code)


def resolve_pio():
    """Return a PlatformIO Core executable path or None."""
    return os.environ.get("PIO") or tool_path("pio")


# ---------------------------------------------------------------------------
# Check results
# ---------------------------------------------------------------------------

PASS = "PASS"
FAIL = "FAIL"
UNAVAILABLE = "UNAVAILABLE"
SKIP = "SKIP"
UNKNOWN_STATE = "UNKNOWN"


class Check:
    """One verification result: a name, a status and an optional detail."""

    def __init__(self, name, status, detail=""):
        self.name = name
        self.status = status
        self.detail = detail

    def line(self):
        return "%-34s %-11s %s" % (self.name + ":", self.status, self.detail)


def print_checks(checks, title=None):
    if title:
        info(title)
    for check in checks:
        info("  " + check.line())


# ---------------------------------------------------------------------------
# Version handling
# ---------------------------------------------------------------------------

def read_prog_version():
    """Return the authoritative version string (without the leading 'v')."""
    text = PARSER_C.read_text(encoding="utf-8")
    match = re.search(r'PROG_VERSION = "v([0-9.]+)"', text)
    if not match:
        die("cannot read PROG_VERSION from %s" % PARSER_C)
    return match.group(1)


def read_prog_build():
    """Return the development build counter PROG_BUILD, or None."""
    text = PARSER_C.read_text(encoding="utf-8")
    match = re.search(r"PROG_BUILD = ([0-9]+)", text)
    return int(match.group(1)) if match else None


def version_key(version):
    return tuple(int(part) for part in version.split("."))


def is_valid_semver(version):
    return bool(SEMVER_RE.match(version or ""))


def is_valid_tag(tag):
    return bool(TAG_RE.match(tag or ""))


def read_version_fields():
    """Return a dict of every release version field currently on disk."""
    fields = {"PROG_VERSION": read_prog_version()}

    manifest = COMPONENT_MANIFEST.read_text(encoding="utf-8")
    match = re.search(r'^version: "([0-9.]+)"', manifest, re.M)
    fields["idf_component.yml"] = match.group(1) if match else None

    props = LIBRARY_PROPERTIES.read_text(encoding="utf-8")
    match = re.search(r"^version=([0-9.]+)$", props, re.M)
    fields["library.properties"] = match.group(1) if match else None

    libjson = LIBRARY_JSON.read_text(encoding="utf-8")
    match = re.search(r'"version": "([0-9.]+)"', libjson)
    fields["library.json"] = match.group(1) if match else None

    for manifest_path in EXAMPLE_MANIFESTS:
        text = manifest_path.read_text(encoding="utf-8")
        match = re.search(r'"\^([0-9.]+)"', text)
        fields[str(manifest_path.relative_to(REPO))] = match.group(1) if match else None

    return fields


def version_consistency_problems():
    """Return the list of version fields that disagree with PROG_VERSION."""
    target = read_prog_version()
    problems = []
    for name, value in read_version_fields().items():
        if value != target:
            problems.append("%s=%s" % (name, value))
    return problems


def bump_source_header(path):
    """Bump the 'Date: YYYY-MM-DD · Build: N' header of a source or manifest."""
    iso_date, _ = now()
    text = path.read_text(encoding="utf-8")

    def replace(match):
        return "Date: %s · Build: %d" % (iso_date, int(match.group(1)) + 1)

    new_text, count = re.subn(
        r"Date: \d{4}-\d{2}-\d{2} · Build: (\d+)", replace, text, count=1
    )
    if count:
        path.write_text(new_text, encoding="utf-8")


def bump_doc_header(path):
    """Bump the 'fileVersion: [n] DD-MM-YYYY - hh:mm' header of a document."""
    if not path.exists():
        return
    _, stamp = now()
    text = path.read_text(encoding="utf-8")

    def replace(match):
        return "fileVersion: [%d] %s" % (int(match.group(1)) + 1, stamp)

    new_text, count = re.subn(
        r"fileVersion: \[(\d+)\] \d{2}-\d{2}-\d{4} - \d{2}:\d{2}", replace, text, count=1
    )
    if count:
        path.write_text(new_text, encoding="utf-8")


def regenerate_shared_sources():
    """Run generate-src.sh; return (ok, output)."""
    return run_command(["/bin/sh", str(GENERATE_SRC)])


def sync_version_fields(target, changed):
    """Synchronise every release version field with `target`.

    Returns the list of files whose version field or install line changed.
    This works even when PROG_VERSION already equals `target` but other fields
    differ, which is the repair case the previous orchestrator could not handle.
    """
    if not is_valid_semver(target):
        die("'%s' is not a valid X.Y.Z version" % target)

    current = read_prog_version()

    if version_key(target) < version_key(current):
        die("refusing to downgrade %s -> %s; use a higher version" % (current, target))

    # PROG_VERSION itself. Version preparation also resets the development
    # build counter and removes the .development marker, so the new official
    # version starts a fresh build series and its release tag never points at
    # a commit containing the marker (Arduino Library Registry protection).
    if current != target:
        text = PARSER_C.read_text(encoding="utf-8")
        text = text.replace('PROG_VERSION = "v%s"' % current, 'PROG_VERSION = "v%s"' % target)
        text, build_count = re.subn(r"PROG_BUILD = [0-9]+", "PROG_BUILD = 0", text, count=1)
        PARSER_C.write_text(text, encoding="utf-8")
        bump_source_header(PARSER_C)
        changed.append("PROG_VERSION: v%s -> v%s" % (current, target))
        if build_count:
            changed.append("PROG_BUILD: reset to 0")
        if DEVELOPMENT_MARKER.exists():
            DEVELOPMENT_MARKER.unlink()
            changed.append(".development: removed for the official release tag")

    # ESP Component Registry manifest.
    text = COMPONENT_MANIFEST.read_text(encoding="utf-8")
    new_text, count = re.subn(r'^version: "[0-9.]+"', 'version: "%s"' % target, text, count=1, flags=re.M)
    if count:
        COMPONENT_MANIFEST.write_text(new_text, encoding="utf-8")
        bump_source_header(COMPONENT_MANIFEST)
        changed.append("idf_component.yml: version -> %s" % target)

    # Arduino library.properties.
    text = LIBRARY_PROPERTIES.read_text(encoding="utf-8")
    new_text, count = re.subn(r"^version=[0-9.]+$", "version=%s" % target, text, count=1, flags=re.M)
    if count:
        LIBRARY_PROPERTIES.write_text(new_text, encoding="utf-8")
        changed.append("library.properties: version -> %s" % target)

    # PlatformIO library.json.
    text = LIBRARY_JSON.read_text(encoding="utf-8")
    new_text, count = re.subn(r'"version": "[0-9.]+"', '"version": "%s"' % target, text, count=1)
    if count:
        LIBRARY_JSON.write_text(new_text, encoding="utf-8")
        changed.append("library.json: version -> %s" % target)

    # ESP-IDF example manifests reference the published component as ^X.Y.Z.
    for manifest_path in EXAMPLE_MANIFESTS:
        text = manifest_path.read_text(encoding="utf-8")
        new_text, count = re.subn(r'"\^[0-9.]+"', '"^%s"' % target, text, count=1)
        if count:
            manifest_path.write_text(new_text, encoding="utf-8")
            bump_source_header(manifest_path)
            changed.append("%s: ^ -> %s" % (manifest_path.relative_to(REPO), target))

    # Documentation install/reference lines. Two formats occur: the ESP-IDF
    # "parserDSMR^X.Y.Z" and the PlatformIO "parserDSMR@^X.Y.Z". The optional
    # "@" before the caret is preserved so each line keeps its own syntax.
    for doc in DOC_FILES:
        if not doc.exists():
            continue
        text = doc.read_text(encoding="utf-8")
        new_text, count = re.subn(
            r"parserDSMR(@?\^)[0-9.]+",
            lambda m: "parserDSMR%s%s" % (m.group(1), target),
            text)
        if count:
            doc.write_text(new_text, encoding="utf-8")
            bump_doc_header(doc)
            changed.append("%s: version reference -> %s" % (doc.relative_to(REPO), target))

    # Regenerate the Arduino-facing src/ from the authoritative component.
    code, output = regenerate_shared_sources()
    if code != 0:
        die("generate-src.sh failed:\n%s" % output)


def verify_version_sync(target):
    """Return the list of version fields that still disagree with `target`."""
    problems = []
    for name, value in read_version_fields().items():
        if value != target:
            problems.append(name)
    return problems


# ---------------------------------------------------------------------------
# Git helpers (read-only unless a command explicitly writes)
# ---------------------------------------------------------------------------

def git(*args, cwd=None):
    code, output = run_command(["git"] + list(args), cwd=cwd or REPO)
    return code, output.strip()


def git_current_branch():
    code, output = git("branch", "--show-current")
    return output if code == 0 else None


def git_head_commit():
    code, output = git("rev-parse", "HEAD")
    return output if code == 0 else None


def git_working_tree_clean():
    code, output = git("status", "--porcelain")
    return code == 0 and not output


def git_local_tag_exists(tag):
    code, output = git("tag", "--list", tag)
    return code == 0 and tag in output.split()


def git_remote_main_sha():
    """Return the remote main SHA without fetching (truly read-only)."""
    code, output = git("ls-remote", "origin", "refs/heads/main")
    if code != 0 or not output:
        return None
    return output.split()[0]


def git_local_main_sha():
    code, output = git("rev-parse", "main")
    return output if code == 0 else None


def git_remote_tags():
    """Return the set of remote tag names."""
    code, output = git("ls-remote", "--tags", "origin")
    tags = set()
    if code == 0:
        for line in output.splitlines():
            if "refs/tags/" in line:
                tags.add(line.split("refs/tags/")[-1].split("^")[0])
    return tags


def git_latest_release_tag():
    """Return the highest local vX.Y.Z tag, or None."""
    code, output = git("tag", "--list", "v*")
    if code != 0:
        return None
    release_tags = [t for t in output.split() if is_valid_tag(t)]
    if not release_tags:
        return None
    return max(release_tags, key=lambda t: version_key(t[1:]))


def git_tag_commit(tag):
    """Return the commit a LOCAL tag points at, or None.

    Works for both annotated and lightweight tags: rev-list resolves a tag
    reference all the way to the commit it names.
    """
    code, output = git("rev-list", "-n", "1", tag)
    if code != 0 or not output.strip():
        return None
    return output.strip()


def git_remote_tag_commit(tag):
    """Return the commit a REMOTE tag points at, or None.

    Annotated tags resolve in two steps: the tag ref points at a tag object
    and the peeled ``^{}`` ref points at the commit. A lightweight tag's ref
    points directly at the commit. Both forms are handled; the peeled commit
    wins when both lines are present.
    """
    code, output = git("ls-remote", "--tags", "origin")
    if code != 0:
        return None
    peeled = None
    direct = None
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        sha, ref = parts[0], parts[1]
        if ref == "refs/tags/%s^{}" % tag:
            peeled = sha
        elif ref == "refs/tags/%s" % tag:
            direct = sha
    return peeled or direct


def tag_tree_version_problems(commit, version):
    """Return the version fields in a tagged tree that disagree with version.

    Reads each authoritative version file at the given commit (read-only) and
    reports every field that does not carry the release version. Used by the
    recovery inspection to verify that the tagged source really is the source
    of the requested official version.
    """
    problems = []
    fields = [
        ("components/parserDSMR/src/dsmr_parser.c",
         r'PROG_VERSION = "v%s"' % re.escape(version), "PROG_VERSION"),
        ("library.properties", r"^version=%s$" % re.escape(version), "library.properties"),
        ("library.json", r'"version": "%s"' % re.escape(version), "library.json"),
        ("components/parserDSMR/idf_component.yml",
         r'^version: "%s"' % re.escape(version), "idf_component.yml"),
    ]
    for path, pattern, name in fields:
        code, output = git("show", "%s:%s" % (commit, path))
        if code != 0:
            problems.append("%s: cannot be read at the tagged commit" % name)
        elif not re.search(pattern, output, re.M):
            problems.append("%s: does not declare version %s" % (name, version))
    return problems


def tag_tree_has_development_marker(commit):
    """True when the .development marker exists in a tagged tree."""
    code, _ = git("cat-file", "-e", "%s:.development" % commit)
    return code == 0


# ---------------------------------------------------------------------------
# Registry state (read-only queries; UNAVAILABLE is never "not published")
# ---------------------------------------------------------------------------

def classify_registry_error(text):
    """Classify a registry query failure into a short human reason."""
    low = (text or "").lower()
    if ("401" in low or "403" in low or "unauthorized" in low
            or "forbidden" in low or "authentication" in low
            or "accountnotauthorized" in low or "login" in low):
        return "authentication failure"
    if ("timed out" in low or "timeout" in low or "unreachable" in low
            or "nodename" in low or "network" in low or "connection" in low):
        return "network failure"
    return "query failed"


def esp_published_versions():
    """Return (status, versions, reason) for the ESP Component Registry.

    status is PASS (confirmed list) or UNAVAILABLE (could not query). An
    unavailable registry is NOT evidence that a version is absent.
    """
    ok, data = http_get_json(ESP_API_URL)
    if not ok:
        return UNAVAILABLE, [], classify_registry_error(data)
    versions = [v.get("version") for v in data.get("versions", []) if v.get("version")]
    return PASS, versions, ""


def pio_latest_version():
    """Return (status, version, reason) for the PlatformIO Registry via the CLI.

    `pio pkg search parserDSMR` prints the package name on one line and the
    version on the next, e.g.::

        Found 1 packages (page 1 of 1)

        mrwheel/parserDSMR
        Library • 1.0.1 • Published on Sun Dec 20 12:23:55 2026

    so the version is taken from the "Library • X.Y.Z" line. The CLI only
    reports the latest version of a package; it cannot confirm the presence
    of an older one.
    """
    pio = resolve_pio()
    if pio is None:
        return UNAVAILABLE, None, "pio not on PATH"
    code, output = run_command([pio, "pkg", "search", "parserDSMR"])
    if code != 0:
        return UNAVAILABLE, None, classify_registry_error(output)
    match = re.search(r"Library\s*•\s*([0-9]+\.[0-9]+\.[0-9]+)", output)
    if not match:
        # No result means the library is not indexed under that name yet.
        if "Found 0 packages" in output or "No libraries" in output:
            return PASS, None, ""
        return UNAVAILABLE, None, classify_registry_error(output)
    return PASS, match.group(1), ""


def _arduino_versions_from_cli():
    """Return (status, versions_or_None, reason) from the local arduino-cli index.

    arduino-cli prints::

        Name: "parserDSMR"
          ...
          Versions: [1.0.1]

    so the indexed versions are parsed from the "Versions: [...]" line. A
    successful query that lists no parserDSMR entry is a confirmed local
    absence (status PASS, empty list); anything else inconclusive is
    UNAVAILABLE with a reason.
    """
    if tool_path("arduino-cli") is None:
        return UNAVAILABLE, None, "arduino-cli not on PATH"
    code, output = run_command(["arduino-cli", "lib", "search", "parserDSMR"])
    if code != 0:
        return UNAVAILABLE, None, classify_registry_error(output)
    match = re.search(r"Versions:\s*\[([0-9.,\s]+)\]", output)
    if match:
        versions = [v.strip() for v in match.group(1).split(",") if v.strip()]
        return PASS, versions, ""
    if "No libraries matching" in output or "No libraries found" in output:
        return PASS, [], ""
    return UNAVAILABLE, None, "unexpected arduino-cli search output"


def _arduino_versions_from_index():
    """Return (status, versions_or_None, reason) from the authoritative index.

    Queries the official Arduino Library Manager index directly. This is the
    cross-check for a local absence (the local arduino-cli cache can be stale)
    and the fallback when arduino-cli is not installed.
    """
    ok, data = http_get_json(ARDUINO_INDEX_URL, timeout=90)
    if not ok:
        return UNAVAILABLE, None, classify_registry_error(data)
    versions = []
    for entry in data.get("libraries", []):
        if str(entry.get("name", "")).lower() == "parserdsmr":
            version = entry.get("version")
            if version:
                versions.append(version)
    return PASS, versions, ""


def arduino_indexed_versions():
    """Return (status, versions, reason) for the Arduino Library Manager index.

    The primary source is the local arduino-cli index (fast). A local absence
    is cross-checked against the authoritative HTTP index before it is
    reported, because the local cache can be stale; the HTTP index is also
    the fallback when arduino-cli is missing. An index that could not be
    queried (UNAVAILABLE) is never evidence that a version is absent.
    """
    status, versions, reason = _arduino_versions_from_cli()
    if status == PASS and versions:
        return PASS, versions, ""
    if status == PASS and not versions:
        # Locally confirmed absence: cross-check the authoritative index so a
        # stale local cache is never reported as a real absence.
        http_status, http_versions, http_reason = _arduino_versions_from_index()
        if http_status == PASS:
            if http_versions:
                merged = sorted(set(versions) | set(http_versions), key=version_key)
                return PASS, merged, "local index was stale; authoritative index queried"
            return PASS, [], ""
        # Authoritative index unreachable: the local absence cannot be fully
        # confirmed, so report it as unavailable rather than guessing.
        return UNAVAILABLE, None, ("local index shows no entry but the "
                                   "authoritative index is unreachable: %s" % http_reason)
    # CLI inconclusive or missing: fall back to the authoritative index.
    http_status, http_versions, http_reason = _arduino_versions_from_index()
    if http_status == PASS:
        return PASS, http_versions, ""
    return UNAVAILABLE, None, reason or http_reason


def channel_publication_state(version):
    """Return a dict of per-channel publication state for `version`.

    Each value is one of:
      PUBLISHED            - confirmed published/indexed on that channel
      NOT_PUBLISHED        - confirmed absent (registry reachable, version missing)
      UNKNOWN              - registry unreachable or inconclusive; cannot tell
    """
    state = {}

    status, versions, _ = esp_published_versions()
    if status != PASS:
        state["espressif"] = UNKNOWN_STATE
    elif version in versions:
        state["espressif"] = "PUBLISHED"
    else:
        state["espressif"] = "NOT_PUBLISHED"

    status, latest, _ = pio_latest_version()
    if status != PASS:
        state["platformio"] = UNKNOWN_STATE
    elif latest is None:
        state["platformio"] = "NOT_PUBLISHED"
    elif version_key(latest) == version_key(version):
        # The CLI reports the latest version; an exact match is confirmed.
        state["platformio"] = "PUBLISHED"
    elif version_key(latest) > version_key(version):
        # A newer version is published; the CLI only reports the latest
        # version, so the state of this older one cannot be confirmed. Never
        # assume it is absent.
        state["platformio"] = UNKNOWN_STATE
    else:
        # The latest published version is the maximum; a higher version cannot
        # exist, so the requested version is confirmed absent.
        state["platformio"] = "NOT_PUBLISHED"

    status, indexed, _ = arduino_indexed_versions()
    if status != PASS:
        state["arduino"] = UNKNOWN_STATE
    elif version in indexed or any(version_key(v) >= version_key(version) for v in indexed):
        state["arduino"] = "PUBLISHED"
    else:
        state["arduino"] = "NOT_PUBLISHED"

    return state


# ---------------------------------------------------------------------------
# GitHub state (read-only; requires gh)
# ---------------------------------------------------------------------------

def gh_available():
    return tool_path("gh") is not None


def gh_ci_status_for_commit(sha):
    """Return (status, detail) for the required CI checks on a commit."""
    if not gh_available():
        return UNAVAILABLE, "gh not on PATH"
    code, output = run_command(
        ["gh", "api", "repos/mrWheel/parserDSMR/commits/%s/check-runs" % sha,
         "--jq", ".check_runs[] | \"\\(.name)=\\(.status):\\(.conclusion)\""]
    )
    if code != 0:
        return UNAVAILABLE, "could not query check runs: %s" % output.strip().splitlines()[-1:]
    found = {}
    for line in output.splitlines():
        if "=" in line:
            name, rest = line.split("=", 1)
            found[name.strip()] = rest.strip()
    missing = [name for name in REQUIRED_CI_CHECKS if name not in found]
    if missing:
        return UNAVAILABLE, "no check runs for: %s" % ", ".join(missing)
    failed = [name for name in REQUIRED_CI_CHECKS
              if not found[name].endswith(":success")]
    if failed:
        return FAIL, "not successful: %s" % ", ".join(failed)
    return PASS, "all %d required checks succeeded" % len(REQUIRED_CI_CHECKS)


def gh_secrets_configured():
    """Return (status, detail). Never reads or prints secret values."""
    if not gh_available():
        return UNAVAILABLE, "gh not on PATH"
    code, output = run_command(["gh", "secret", "list"])
    if code != 0:
        return UNAVAILABLE, "could not list secrets (admin rights required)"
    present = set()
    for line in output.splitlines():
        name = line.split()[0] if line.split() else ""
        if name:
            present.add(name)
    missing = [name for name in REQUIRED_SECRETS if name not in present]
    if missing:
        return FAIL, "missing secrets: %s" % ", ".join(missing)
    return PASS, "all required secrets configured"


def gh_environment_protected():
    """Verify that production exists without a manual approval gate."""
    if not gh_available():
        return UNAVAILABLE, "gh not on PATH"
    code, output = run_command(
        ["gh", "api", "repos/mrWheel/parserDSMR/environments/production",
         "--jq",
         "[.protection_rules[] | select(.type == \"required_reviewers\" or "
         ".type == \"wait_timer\") | .type] | join(\",\")"]
    )
    if code != 0:
        return UNAVAILABLE, "could not query the production environment"
    approval_gates = output.strip()
    if approval_gates:
        return FAIL, "remove manual approval gates: %s" % approval_gates
    return PASS, "production environment exists without manual approval gates"


def gh_release_workflow_exists():
    """Return (status, detail) for the release workflow on the default branch."""
    if not gh_available():
        return UNAVAILABLE, "gh not on PATH"
    code, output = run_command(
        ["gh", "api", "repos/mrWheel/parserDSMR/contents/.github/workflows/release.yml",
         "--jq", ".name"]
    )
    if code != 0:
        return FAIL, "release.yml not found on the default branch"
    return PASS, "release.yml present"


def gh_latest_main_ci():
    """Return (status, detail) for the most recent CI run on main."""
    if not gh_available():
        return UNAVAILABLE, "gh not on PATH"
    code, output = run_command(
        ["gh", "run", "list", "--workflow", "ci.yml", "--branch", "main",
         "--limit", "1", "--json", "conclusion,status,headSha",
         "--jq", ".[0] | \"\\(.status):\\(.conclusion) @\\(.headSha[0:7])\""]
    )
    if code != 0 or not output.strip():
        return UNAVAILABLE, "no CI run found for main"
    return PASS, output.strip()


def gh_release_runs_for_commit(sha):
    """Return the release.yml runs whose head commit is exactly `sha`.

    Runs are matched by the exact head SHA and the push event; development
    build workflow runs belong to a different workflow and can never match.
    The result is sorted oldest-first by run id so the caller can pick the
    most recent match deterministically. An empty list means no run was
    found (or the query failed; the caller reports that separately).
    """
    if not gh_available():
        return []
    code, output = run_command(
        ["gh", "run", "list", "--workflow", "release.yml", "--commit", sha,
         "--limit", "30",
         "--json", "databaseId,event,status,conclusion,headSha,createdAt",
         "--jq", ".[] | \"\\(.databaseId) \\(.event) \\(.status):\\(.conclusion) \\(.headSha) \\(.createdAt)\""]
    )
    if code != 0:
        return []
    runs = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0].isdigit() and parts[1] == "push" and parts[3] == sha:
            status, _, conclusion = parts[2].partition(":")
            runs.append({
                "databaseId": int(parts[0]),
                "event": parts[1],
                "status": status,
                "conclusion": conclusion,
                "headSha": parts[3],
                "createdAt": parts[4] if len(parts) > 4 else "",
            })
    runs.sort(key=lambda run: run["databaseId"])
    return runs


def gh_release_exists(tag):
    """Return (exists, url) for the GitHub Release of a tag.

    exists is True (release present), False (confirmed absent) or None
    (the query failed or was inconclusive — never assume absence). The url
    is the human-readable release page.
    """
    if not gh_available():
        return None, None
    code, output = run_command(
        ["gh", "api", "repos/mrWheel/parserDSMR/releases/tags/%s" % tag, "--jq", ".url"]
    )
    if code == 0:
        return True, "https://github.com/mrWheel/parserDSMR/releases/tag/%s" % tag
    low = output.lower()
    if "not found" in low or "http 404" in low:
        return False, None
    return None, None


def gh_historical_workflow_compatibility(sha):
    """Return (status, detail) comparing the release.yml at a tagged commit
    with the current publication safeguards.

    The release workflow stored at an old tag can predate the current
    safeguards (ESP-IDF environment initialization, duplicate-publication
    detection, build-tag classification). Rerunning such a historical run is
    not sufficient; the recovery workflow exists precisely for that case.
    """
    if not gh_available():
        return UNAVAILABLE, "gh not on PATH"
    code, output = run_command(
        ["gh", "api",
         "repos/mrWheel/parserDSMR/contents/.github/workflows/release.yml?ref=%s" % sha,
         "--jq", ".content"]
    )
    if code != 0:
        return UNAVAILABLE, "release.yml not found at the tagged commit"
    try:
        text = base64.b64decode("".join(output.split())).decode("utf-8", "replace")
    except ValueError:
        return UNAVAILABLE, "could not decode the historical workflow"
    missing = []
    if "export.sh" not in text:
        missing.append("ESP-IDF environment initialization before compote")
    if "Determine publication state" not in text:
        missing.append("registry duplicate-publication detection")
    if "classification" not in text:
        missing.append("development build tag classification")
    if missing:
        return FAIL, ("the historical workflow lacks: %s; rerunning the original "
                      "run is not sufficient" % "; ".join(missing))
    return PASS, "the historical workflow contains the current publication safeguards"


def gh_recovery_workflow_available():
    """Return (status, detail) for the recovery workflow on the default branch."""
    if not gh_available():
        return UNAVAILABLE, "gh not on PATH"
    code, output = run_command(
        ["gh", "api",
         "repos/mrWheel/parserDSMR/contents/.github/workflows/%s?ref=main" % RECOVERY_WORKFLOW,
         "--jq", ".name"]
    )
    if code != 0:
        return FAIL, "%s not found on main" % RECOVERY_WORKFLOW
    return PASS, "%s present on main" % RECOVERY_WORKFLOW


def gh_dispatch_recovery(version):
    """Dispatch the recovery workflow on main for an official release version.

    Returns (ok, run_id_or_error). The dispatched run is located by polling
    the run list; the highest run id is the deterministic "most recent" pick.
    """
    code, output = run_command(
        ["gh", "workflow", "run", RECOVERY_WORKFLOW, "--ref", "main",
         "-f", "version=%s" % version]
    )
    if code != 0:
        return False, output.strip() or "gh workflow run failed"
    for _ in range(10):
        code, output = run_command(
            ["gh", "run", "list", "--workflow", RECOVERY_WORKFLOW, "--limit", "5",
             "--json", "databaseId", "--jq", ".[] | .databaseId"]
        )
        if code == 0:
            run_ids = [int(line) for line in output.split() if line.isdigit()]
            if run_ids:
                return True, max(run_ids)
        time.sleep(2)
    return False, ("the recovery workflow was dispatched but no run appeared "
                   "within 20 s; check %s" % ACTIONS_RUNS_URL)


# ---------------------------------------------------------------------------
# Test suites
# ---------------------------------------------------------------------------

def test_host():
    """Host tests: the portable C11 core with sanitizers."""
    code, output = run_command(["make", "run"], cwd=REPO / "test/host")
    match = re.search(r"(\d+) checks, (\d+) failures", output)
    if code != 0 or not match:
        last = output.strip().splitlines()[-1] if output.strip() else "no output"
        return FAIL, last
    checks, failures = match.group(1), match.group(2)
    return (PASS if failures == "0" else FAIL), "%s checks, %s failures" % (checks, failures)


def test_esp_idf_builds():
    """ESP-IDF builds: root project + both example wrappers for ESP32-S3."""
    if tool_path("idf.py") is None:
        return UNAVAILABLE, "idf.py not on PATH (run in an ESP-IDF terminal)"

    projects = [(".", "root"), ("examples/live_uart", "live_uart"), ("examples/stored_telegram", "stored_telegram")]
    built = []
    for relative, name in projects:
        run_command(["idf.py", "set-target", "esp32s3"], cwd=REPO / relative)
        code, output = run_command(["idf.py", "build"], cwd=REPO / relative)
        if code == 0 and "Project build complete" in output:
            built.append(name)
        else:
            return FAIL, "%s failed to build" % name

    return PASS, "root + live_uart + stored_telegram built (3/3)"


def test_arduino():
    """Arduino example matrix + Library Manager lint."""
    if tool_path("arduino-cli") is None or tool_path("arduino-lint") is None:
        return UNAVAILABLE, "arduino-cli / arduino-lint not on PATH"

    boards = ["esp32:esp32:esp32", "esp32:esp32:esp32s3", "esp8266:esp8266:nodemcuv2"]
    examples = ["BasicParser", "P1Reader", "AdvancedParser"]
    compiled = 0
    total = 0
    for board in boards:
        for example in examples:
            total += 1
            code, _ = run_command(
                ["arduino-cli", "compile", "--fqbn", board, "--library", str(REPO),
                 "examples/%s/%s.ino" % (example, example)]
            )
            if code == 0:
                compiled += 1

    # Lint mode depends on the repository state. In the official state (no
    # .development marker) the library is registered in the Library Manager
    # index, so "update" validates an already-registered library ("submit" is
    # only for first-time registration and fails with LP017 once the name is
    # in the index). In the development state the .development marker
    # intentionally blocks Library Manager indexing (rule LS006, an error in
    # strict mode); the Library Manager acceptance rules are then relaxed to
    # specification without LM rules while every other rule stays enforced.
    # The official release commit never carries the marker and is always
    # linted in full update mode.
    if DEVELOPMENT_MARKER.exists():
        lint_command = ["arduino-lint", "--library-manager", "false",
                        "--compliance", "specification"]
    else:
        lint_command = ["arduino-lint", "--library-manager", "update",
                        "--compliance", "strict"]
    lint_code, _ = run_command(lint_command, cwd=REPO)

    build_status = PASS if compiled == total else FAIL
    lint_status = PASS if lint_code == 0 else FAIL
    overall = PASS if build_status == PASS and lint_status == PASS else FAIL
    detail = "%d/%d example builds; arduino-lint %s" % (
        compiled, total, "clean" if lint_code == 0 else "failed")
    return overall, detail


def test_platformio():
    """PlatformIO build matrix, adapter test and staged example."""
    pio = resolve_pio()
    if pio is None:
        return UNAVAILABLE, "pio not on PATH (set $PIO or install PlatformIO)"

    code, output = run_command(["/bin/sh", str(RUN_PIO_TESTS)], env={"PIO": pio})
    if code == 0 and "All PlatformIO tests passed" in output:
        return PASS, "build matrix + ESP-IDF adapter test + staged example"
    lines = [line for line in output.strip().splitlines() if line.strip()]
    return FAIL, lines[-1] if lines else "platformio tests failed"


def toolchain_versions():
    """Collect toolchain versions for the test report (best effort)."""
    lines = []
    for name, version_args in [
        ("arduino-cli", ["version"]),
        ("arduino-lint", ["--version"]),
    ]:
        if tool_path(name):
            code, output = run_command([name] + version_args)
            if code == 0:
                lines.append("%s %s" % (name, output.strip().splitlines()[0] if output.strip() else "?"))
    pio = resolve_pio()
    if pio:
        code, output = run_command([pio, "--version"])
        if code == 0:
            lines.append("pio %s" % output.strip())
    if tool_path("idf.py"):
        code, output = run_command(["idf.py", "--version"])
        if code == 0:
            first = output.strip().splitlines()
            lines.append("idf.py %s" % (first[0] if first else "?"))
    return "; ".join(lines) if lines else "unknown"


def write_test_results(version, commit, suites, overall):
    """Record the test run in testResults.md inside the managed result block."""
    iso_date, _ = now()

    lines = []
    lines.append(RESULTS_BEGIN)
    lines.append("")
    lines.append("**Version:** %s · **Commit:** %s · **Date:** %s · **Run by:** `scripts/publish.py --test`"
                 % (version, commit[:12] if commit else "?", iso_date))
    lines.append("")
    lines.append("Toolchains: %s" % toolchain_versions())
    lines.append("")
    for suite_name, (status, detail) in suites.items():
        lines.append("- %s: **%s** — %s" % (suite_name, status, detail))
    lines.append("")
    lines.append("**Overall: %s**" % overall)
    lines.append("")
    lines.append(RESULTS_END)

    block = "\n".join(lines)
    original = TEST_RESULTS.read_text(encoding="utf-8")
    text = original

    begin_marker = RESULTS_BEGIN if RESULTS_BEGIN in text else LEGACY_RESULTS_BEGIN
    if begin_marker in text and RESULTS_END in text:
        start = text.index(begin_marker)
        end = text.index(RESULTS_END) + len(RESULTS_END)
        text = text[:start] + block + text[end:]
    else:
        legacy = re.compile(r"## 2\. Latest (?:release )?host-test results?.*?(?=\n## |\Z)", re.DOTALL)
        if legacy.search(text):
            text = legacy.sub("## 2. Latest release test results\n\n" + block + "\n", text, count=1)
        else:
            text = text.rstrip() + "\n\n## Latest release test results\n\n" + block + "\n"

    if text == original:
        return

    _, stamp = now()
    text, count = re.subn(
        r"fileVersion: \[(\d+)\] \d{2}-\d{2}-\d{4} - \d{2}:\d{2}",
        lambda m: "fileVersion: [%d] %s" % (int(m.group(1)) + 1, stamp),
        text, count=1,
    )
    TEST_RESULTS.write_text(text, encoding="utf-8")


def overall_status(suites):
    """PASS if every suite passed; FAIL if any failed; else INCOMPLETE."""
    statuses = [status for status, _ in suites.values()]
    if all(status == PASS for status in statuses):
        return PASS
    if any(status == FAIL for status in statuses):
        return FAIL
    return "INCOMPLETE"


def run_full_test_suite(write_report=True):
    """Run every suite and return (suites dict, overall status)."""
    info("Running the full verification suite ...")
    info("  host tests ...")
    host = test_host()
    info("  ESP-IDF builds ...")
    esp = test_esp_idf_builds()
    info("  Arduino examples + lint ...")
    arduino = test_arduino()
    info("  PlatformIO matrix ...")
    platformio = test_platformio()

    suites = {
        "Host tests": host,
        "ESP-IDF builds": esp,
        "Arduino builds and lint": arduino,
        "PlatformIO matrix": platformio,
    }
    overall = overall_status(suites)

    if write_report:
        version = read_prog_version()
        commit = git_head_commit()
        write_test_results(version, commit, suites, overall)

    info("")
    for name, (status, detail) in suites.items():
        info("  %-24s %-11s %s" % (name, status, detail))
    info("  Overall: %s" % overall)
    return suites, overall


# ---------------------------------------------------------------------------
# Packaging
# ---------------------------------------------------------------------------

PIO_PACKAGE_REQUIRED = [
    "library.json",
    "LICENSE",
    "README.md",
    "src/dsmr_parser.c",
    "src/dsmr_parser.h",
    "src/dsmr_uart_arduino.cpp",
    "src/dsmr_uart_arduino.h",
    "src/espidf/dsmr_uart_esp32.c",
    "examples/BasicParser/src/BasicParser.ino",
]
PIO_PACKAGE_FORBIDDEN_SUBSTRINGS = [
    ".github/",
    ".git/",
    ".DS_Store",
    "PUBLISHING.md",
    "publish.md",
    "testResults.md",
    "projectPrompt.md",
    ".tar.gz",
    "sdkconfig",
    "build/",
]


def list_tarball_members(tarball):
    code, output = run_command(["tar", "-tzf", str(tarball)])
    if code != 0:
        return None
    return [line.strip() for line in output.splitlines() if line.strip()]


def validate_platformio_package(version):
    """Validate the staged PlatformIO package contents. Returns a Check.

    `pio pkg pack` produces a flat archive (members such as `library.json` and
    `src/dsmr_parser.c`, with no leading package directory), so the required
    paths are matched against the raw member list.
    """
    tarball = DIST_DIR / "platformio" / ("parserDSMR-%s.tar.gz" % version)
    if not tarball.exists():
        return Check("PlatformIO package", FAIL, "not found: %s" % tarball)

    members = list_tarball_members(tarball)
    if members is None:
        return Check("PlatformIO package", FAIL, "could not list tarball contents")

    names = set(members)
    missing = [required for required in PIO_PACKAGE_REQUIRED if required not in names]
    forbidden = [member for member in members
                 if any(bad in member for bad in PIO_PACKAGE_FORBIDDEN_SUBSTRINGS)]

    if missing:
        return Check("PlatformIO package", FAIL, "missing: %s" % ", ".join(missing))
    if forbidden:
        return Check("PlatformIO package", FAIL, "forbidden content: %s" % ", ".join(forbidden[:5]))

    size = tarball.stat().st_size
    return Check("PlatformIO package", PASS, "%s (%d bytes, %d files)" % (tarball, size, len(members)))


def generate_packages(version):
    """Generate the distribution packages and validate them. Returns checks."""
    checks = []

    pio = resolve_pio()
    if pio is None:
        checks.append(Check("PlatformIO package", UNAVAILABLE, "pio not on PATH"))
    else:
        code, output = run_command(["/bin/sh", str(PACKAGE_PIO)], env={"PIO": pio})
        if code != 0:
            last = output.strip().splitlines()[-1] if output.strip() else "no output"
            checks.append(Check("PlatformIO package", FAIL, "package-platformio.sh failed: %s" % last))
        else:
            checks.append(validate_platformio_package(version))

    if tool_path("compote") is None:
        checks.append(Check("ESP-IDF component package", UNAVAILABLE,
                            "compote not on PATH (the release workflow packs and uploads it)"))
    else:
        code, output = run_command(
            ["compote", "component", "pack", "--name", "parserDSMR"], cwd=COMPONENT_DIR)
        if code != 0:
            checks.append(Check("ESP-IDF component package", FAIL, "compote pack failed"))
        else:
            checks.append(Check("ESP-IDF component package", PASS, "packed with compote"))

    return checks


# ---------------------------------------------------------------------------
# Publication prerequisites
# ---------------------------------------------------------------------------

def check_distribution_packages(version):
    """Read-only validation of the distribution packages already on disk.

    This never regenerates anything, so publication preflight cannot dirty the
    working tree. A missing package means --prepare/--package has not run yet.
    """
    tarball = DIST_DIR / "platformio" / ("parserDSMR-%s.tar.gz" % version)
    if not tarball.exists():
        return Check("Distribution packages", FAIL,
                     "no PlatformIO package for %s; run --prepare or --package first" % version)
    return validate_platformio_package(version)


def publication_prerequisites(version):
    """Run every read-only publication prerequisite. Returns a list of Check.

    This never modifies tracked files: testResults.md is read (not rewritten),
    generated sources are re-checked in a temporary copy, and distribution
    packages are validated on disk (not regenerated). The working tree stays
    clean throughout publication preflight.
    """
    checks = []

    branch = git_current_branch()
    checks.append(Check("On main branch", PASS if branch == "main" else FAIL,
                        "current branch: %s" % branch))

    clean = git_working_tree_clean()
    checks.append(Check("Working tree clean", PASS if clean else FAIL,
                        "clean" if clean else "uncommitted changes present"))

    local_main = git_local_main_sha()
    remote_main = git_remote_main_sha()
    if remote_main is None:
        checks.append(Check("Local matches remote main", UNAVAILABLE, "could not read remote main"))
    elif local_main == remote_main:
        checks.append(Check("Local matches remote main", PASS, local_main[:12]))
    else:
        checks.append(Check("Local matches remote main", FAIL,
                            "local %s != remote %s" % ((local_main or "?")[:12], remote_main[:12])))

    problems = version_consistency_problems()
    checks.append(Check("Version fields synchronized", PASS if not problems else FAIL,
                        "all fields agree on %s" % version if not problems
                        else "disagree: %s (run --sync)" % ", ".join(problems)))

    checks.append(check_generated_sources())

    # Arduino Library Registry protection: the official release tag must never
    # point at a commit containing the .development marker. Version
    # preparation removes it; refuse to tag while it is present. A clean
    # working tree (checked above) guarantees the file is absent from HEAD
    # as well when it is absent here.
    marker_present = DEVELOPMENT_MARKER.exists()
    checks.append(Check("Development marker absent",
                        PASS if not marker_present else FAIL,
                        ".development absent" if not marker_present
                        else ".development present; version preparation must remove it (see publish.md)"))

    head = git_head_commit()
    tag = "v%s" % version
    checks.append(Check("Release tag version valid", PASS if is_valid_tag(tag) else FAIL, tag))

    local_tag = git_local_tag_exists(tag)
    checks.append(Check("Release tag not local", PASS if not local_tag else FAIL,
                        "free" if not local_tag else "%s already exists locally" % tag))

    remote_tag = tag in git_remote_tags()
    checks.append(Check("Release tag not remote", PASS if not remote_tag else FAIL,
                        "free" if not remote_tag else "%s already exists remotely" % tag))

    state = channel_publication_state(version)
    published_channels = [name for name, value in state.items() if value == "PUBLISHED"]
    unknown_channels = [name for name, value in state.items() if value == UNKNOWN_STATE]
    if published_channels:
        checks.append(Check("Version not already published", FAIL,
                            "already published on: %s" % ", ".join(published_channels)))
    elif unknown_channels:
        checks.append(Check("Version not already published", UNAVAILABLE,
                            "could not verify: %s" % ", ".join(unknown_channels)))
    else:
        checks.append(Check("Version not already published", PASS, "absent from all reachable registries"))

    ci_status, ci_detail = gh_ci_status_for_commit(head) if head else (UNAVAILABLE, "no HEAD commit")
    checks.append(Check("CI passed for exact commit", ci_status, ci_detail))

    secret_status, secret_detail = gh_secrets_configured()
    checks.append(Check("Publication credentials configured", secret_status, secret_detail))

    env_status, env_detail = gh_environment_protected()
    checks.append(Check("Production environment automatic", env_status, env_detail))

    workflow_status, workflow_detail = gh_release_workflow_exists()
    checks.append(Check("Release workflow available", workflow_status, workflow_detail))

    checks.append(check_distribution_packages(version))

    return checks


def prerequisites_pass(checks):
    return all(check.status == PASS for check in checks)


def print_publication_summary(version, checks):
    info("")
    info("Publication summary")
    info("  %-26s %s" % ("Version:", version))
    info("  %-26s %s" % ("Branch:", git_current_branch()))
    info("  %-26s %s" % ("Commit:", git_head_commit()))
    info("  %-26s %s" % ("Working tree:", "CLEAN" if git_working_tree_clean() else "DIRTY"))
    for check in checks:
        info("  %-26s %s" % (check.name + ":", check.status))


# ---------------------------------------------------------------------------
# Interactive confirmation
# ---------------------------------------------------------------------------

def confirm_publication(version, input_func=None, output_func=None):
    """Require the owner to type the exact confirmation string.

    A bare Enter (or anything else) cancels. Returns True only on an exact
    'PUBLISH <version>' match.
    """
    prompt = input_func or input
    emit = output_func or (lambda text: None)

    emit("You are about to publish parserDSMR version %s." % version)
    emit("")
    emit("This will push Git tag v%s to GitHub and initiate" % version)
    emit("publication to the supported distribution channels.")
    emit("")
    emit("Pushing the tag also makes the version eligible for indexing by")
    emit("the Arduino Library Manager within about an hour.")
    emit("")
    expected = "PUBLISH %s" % version
    emit("Type %s to continue:" % expected)
    try:
        answer = prompt("")
    except (EOFError, KeyboardInterrupt):
        return False
    return (answer or "").strip() == expected


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_status():
    """Comprehensive read-only status report."""
    info("parserDSMR publication status")
    info("=============================")

    branch = git_current_branch()
    head = git_head_commit()
    clean = git_working_tree_clean()
    info("Branch:              %s" % branch)
    info("Commit:              %s" % head)
    info("Working tree:        %s" % ("clean" if clean else "DIRTY"))

    local_main = git_local_main_sha()
    remote_main = git_remote_main_sha()
    if remote_main is None:
        info("Local vs remote main: UNAVAILABLE (could not read remote)")
    elif local_main == remote_main:
        info("Local vs remote main: in sync (%s)" % local_main[:12])
    else:
        info("Local vs remote main: OUT OF SYNC (local %s, remote %s)"
             % ((local_main or "?")[:12], remote_main[:12]))

    info("")
    info("Versions")
    version = read_prog_version()
    info("  PROG_VERSION:          v%s" % version)
    prog_build = read_prog_build()
    info("  PROG_BUILD:            %s" % (prog_build if prog_build is not None else "?"))
    for name, value in read_version_fields().items():
        if name != "PROG_VERSION":
            info("  %-20s %s" % (name + ":", value))
    problems = version_consistency_problems()
    info("  Consistency:           %s" % ("PASS" if not problems else "FAIL (%s)" % ", ".join(problems)))

    info("")
    info("Tags")
    tag = "v%s" % version
    local_tag_commit = git_tag_commit(tag) if git_local_tag_exists(tag) else None
    remote_tag_commit = git_remote_tag_commit(tag)
    info("  Current official tag %s:" % tag)
    info("    local:                 %s" % ("commit %s" % local_tag_commit if local_tag_commit else "absent"))
    info("    remote:                %s" % ("commit %s" % remote_tag_commit if remote_tag_commit else "absent"))
    if local_tag_commit and remote_tag_commit and local_tag_commit != remote_tag_commit:
        info("    WARNING:             local and remote tags point at different commits;"
             " reconcile them before recovery (publish.md, Recovery)")
    info("  Latest local release tag:  %s" % (git_latest_release_tag() or "none"))
    remote_release = sorted((t for t in git_remote_tags() if is_valid_tag(t)),
                            key=lambda t: version_key(t[1:]))
    info("  Latest remote release tag: %s" % (remote_release[-1] if remote_release else "none"))

    info("")
    info("Published versions")
    esp_status, esp_versions, esp_reason = esp_published_versions()
    info("  ESP Component Registry: %s %s%s"
         % (esp_status, ", ".join(esp_versions) if esp_versions else "",
            " (%s)" % esp_reason if esp_reason else ""))
    pio_status, pio_version, pio_reason = pio_latest_version()
    info("  PlatformIO Registry:    %s %s%s"
         % (pio_status, pio_version or "", " (%s)" % pio_reason if pio_reason else ""))
    arduino_status, arduino_versions, arduino_reason = arduino_indexed_versions()
    info("  Arduino Library Mgr:    %s %s%s"
         % (arduino_status,
            ", ".join(arduino_versions) if arduino_versions else "not indexed",
            " (%s)" % arduino_reason if arduino_reason else ""))

    info("")
    info("Release state for v%s" % version)
    release_exists, release_url = gh_release_exists(tag)
    state = channel_publication_state(version)
    published = [name for name, value in state.items() if value == "PUBLISHED"]
    missing = [name for name, value in state.items() if value == "NOT_PUBLISHED"]
    unknown = [name for name, value in state.items() if value == UNKNOWN_STATE]
    tag_pushed = remote_tag_commit is not None
    release_ok = release_exists is True

    info("  GitHub Release object:    %s"
         % ("yes (%s)" % release_url if release_ok
            else ("no" if release_exists is False else "could not be verified")))
    info("  .development marker:      %s"
         % ("present (development state)" if DEVELOPMENT_MARKER.exists() else "absent (official state)"))
    info("  Channels published:       %s" % (", ".join(published) if published else "none"))

    info("")
    info("Recovery assessment")
    if not tag_pushed:
        info("  The release tag has not been pushed; there is nothing to recover.")
        info("  Recommended next command:")
        info("  python3 scripts/publish.py --publish --dry-run")
        info("  (the normal publication flow; see publish.md)")
    else:
        partially_published = bool(published) and (bool(missing) or not release_ok)
        info("  Partially published:      %s" % ("yes" if partially_published else "no"))
        if not missing and not unknown and release_ok:
            info("  Recovery required:         no (v%s is fully published)" % version)
            info("  Recommended next command:")
            info("  none — verify the channels if needed (publish.md, section 33)")
        elif unknown:
            info("  Recovery required:         yes, but BLOCKED until the unreachable")
            info("  state can be verified (%s)" % ", ".join(unknown))
            info("  Recommended next command:")
            info("  python3 scripts/publish.py --resume %s --dry-run" % version)
        else:
            info("  Recovery required:         yes")
            info("  Recommended next command:")
            info("  python3 scripts/publish.py --resume %s --dry-run" % version)

    info("")
    info("Tools")
    for name in ["git", "make", "idf.py", "arduino-cli", "arduino-lint", "pio", "compote", "gh"]:
        path = resolve_pio() if name == "pio" else tool_path(name)
        info("  %-14s %s" % (name, path or "NOT FOUND"))

    info("")
    info("Publication prerequisites")
    secret_status, secret_detail = gh_secrets_configured()
    info("  Secrets:               %s (%s)" % (secret_status, secret_detail))
    env_status, env_detail = gh_environment_protected()
    info("  Environment:           %s (%s)" % (env_status, env_detail))
    workflow_status, workflow_detail = gh_release_workflow_exists()
    info("  Release workflow:      %s (%s)" % (workflow_status, workflow_detail))
    recovery_status, recovery_detail = gh_recovery_workflow_available()
    info("  Recovery workflow:     %s (%s)" % (recovery_status, recovery_detail))
    if head:
        ci_status, ci_detail = gh_ci_status_for_commit(head)
        info("  CI for HEAD:           %s (%s)" % (ci_status, ci_detail))

    info("")
    info("Latest CI on main:       %s" % gh_latest_main_ci()[1])

    info("")
    info("Note: an UNAVAILABLE registry is not proof that a version is absent.")
    info("Never trust this report alone to authorise publication; use --publish")
    info("which re-checks every prerequisite before it will create a tag.")


def cmd_version(target):
    """Synchronise every version field with an explicit target version."""
    if not is_valid_semver(target):
        die("'%s' is not a valid X.Y.Z version" % target)

    tag = "v%s" % target
    if git_local_tag_exists(tag):
        die("tag %s already exists locally; refusing to republish" % tag)
    if tag in git_remote_tags():
        die("tag %s already exists remotely; refusing to republish" % tag)

    state = channel_publication_state(target)
    published = [name for name, value in state.items() if value == "PUBLISHED"]
    if published:
        die("version %s is already published on: %s" % (target, ", ".join(published)))

    changed = []
    sync_version_fields(target, changed)

    info("Synchronised version %s across the repository:" % target)
    for change in changed:
        info("  %s" % change)
    if not changed:
        info("  (nothing changed; already synchronized)")

    remaining = verify_version_sync(target)
    if remaining:
        die("version fields still disagree: %s" % ", ".join(remaining))
    info("All version fields now agree on %s." % target)
    info("No tag was created and nothing was published.")


def cmd_sync():
    """Synchronise every version field with the current PROG_VERSION."""
    version = read_prog_version()
    changed = []
    sync_version_fields(version, changed)

    info("Synchronised all fields with PROG_VERSION v%s:" % version)
    for change in changed:
        info("  %s" % change)
    if not changed:
        info("  (nothing changed; already synchronized)")

    remaining = verify_version_sync(version)
    if remaining:
        die("version fields still disagree: %s" % ", ".join(remaining))
    info("All version fields now agree on %s. Nothing was published." % version)


def cmd_check():
    """Read-only verification of everything a release depends on."""
    info("parserDSMR release readiness checks")
    info("===================================")
    checks = []

    version = read_prog_version()
    checks.append(Check("PROG_VERSION valid", PASS if is_valid_semver(version) else FAIL, "v%s" % version))

    problems = version_consistency_problems()
    checks.append(Check("Version consistency", PASS if not problems else FAIL,
                        "all fields agree on %s" % version if not problems
                        else ", ".join(problems)))

    # Generated-source consistency without touching the working tree: regenerate
    # in a temporary copy and diff against the committed src/.
    checks.append(check_generated_sources())

    status, detail = check_required_files(
        [COMPONENT_MANIFEST, LIBRARY_PROPERTIES, LIBRARY_JSON, TEST_RESULTS])
    checks.append(Check("Required manifests", status, detail))
    status, detail = check_required_files(
        [PARSER_C, PARSER_H, COMPONENT_DIR / "src/dsmr_decode.c",
         COMPONENT_DIR / "adapter/dsmr_uart_esp32.c"])
    checks.append(Check("Required sources", status, detail))
    status, detail = check_examples()
    checks.append(Check("Required examples", status, detail))
    license_ok = (REPO / "LICENSE").exists()
    checks.append(Check("License", PASS if license_ok else FAIL,
                        "LICENSE present" if license_ok else "LICENSE missing"))
    status, detail = check_distribution_config()
    checks.append(Check("Distribution config", status, detail))

    for name in ["git", "make", "pio", "arduino-cli", "arduino-lint"]:
        checks.append(Check("Tool: %s" % name, PASS if tool_path(name) else UNAVAILABLE,
                            "" if tool_path(name) else "not on PATH"))
    checks.append(Check("Tool: idf.py", PASS if tool_path("idf.py") else UNAVAILABLE,
                        "" if tool_path("idf.py") else "not on PATH (ESP-IDF terminal)"))
    checks.append(Check("Tool: compote", PASS if tool_path("compote") else UNAVAILABLE,
                        "" if tool_path("compote") else "not on PATH (ESP-IDF terminal)"))

    branch = git_current_branch()
    checks.append(Check("Git branch", PASS if branch == "main" else FAIL, "on %s" % branch))
    checks.append(Check("Git working tree", PASS if git_working_tree_clean() else FAIL,
                        "clean" if git_working_tree_clean() else "dirty"))

    tag = "v%s" % version
    checks.append(Check("Release tag availability", PASS if not git_local_tag_exists(tag) else FAIL,
                        "%s free locally" % tag if not git_local_tag_exists(tag) else "%s exists" % tag))

    state = channel_publication_state(version)
    published = [name for name, value in state.items() if value == "PUBLISHED"]
    checks.append(Check("Publication conflict", PASS if not published else FAIL,
                        "no channel has %s" % version if not published
                        else "already published on: %s" % ", ".join(published)))

    print_checks(checks)

    mandatory = [c for c in checks if c.status in (FAIL,)]
    if mandatory:
        info("")
        info("FAIL: %d check(s) failed. Run `publish.py --sync` to fix version fields" % len(mandatory))
        info("and `publish.py --test` to run the suite. See publish.md for details.")
        sys.exit(1)
    info("")
    info("PASS: all mandatory checks succeeded.")


def check_generated_sources():
    """Regenerate src/ in a temp copy and compare with the committed copy."""
    with tempfile.TemporaryDirectory() as temp_dir:
        temp = Path(temp_dir)
        (temp / "scripts").mkdir()
        (temp / "components/parserDSMR/src").mkdir(parents=True)
        (temp / "components/parserDSMR/include").mkdir(parents=True)
        shutil.copytree(REPO / "src", temp / "src")
        shutil.copy(GENERATE_SRC, temp / "scripts/generate-src.sh")
        for source in (COMPONENT_DIR / "src").glob("*"):
            shutil.copy(source, temp / "components/parserDSMR/src" / source.name)
        shutil.copy(COMPONENT_DIR / "include/dsmr_parser.h",
                    temp / "components/parserDSMR/include/dsmr_parser.h")

        code, output = run_command(["/bin/sh", str(temp / "scripts/generate-src.sh")])
        if code != 0:
            return Check("Generated sources", FAIL, "generate-src.sh failed in temp copy")

        diff_code, diff_output = run_command(
            ["diff", "-r", str(temp / "src"), str(REPO / "src")])
        if diff_code != 0:
            return Check("Generated sources", FAIL,
                        "src/ is out of date; run scripts/generate-src.sh and commit")
    return Check("Generated sources", PASS, "src/ matches the component sources")


def check_required_files(paths):
    """Return (status, detail) for a list of required repository files."""
    missing = [str(path.relative_to(REPO)) for path in paths if not path.exists()]
    if missing:
        return FAIL, "missing: %s" % ", ".join(missing)
    return PASS, "%d file(s) present" % len(paths)


def check_examples():
    """Return (status, detail) for the required Arduino examples."""
    required = ["examples/BasicParser/BasicParser.ino",
                "examples/P1Reader/P1Reader.ino",
                "examples/AdvancedParser/AdvancedParser.ino"]
    missing = [name for name in required if not (REPO / name).exists()]
    if missing:
        return FAIL, "missing: %s" % ", ".join(missing)
    return PASS, "3 Arduino examples present"


def check_distribution_config():
    """Return (status, detail) for the distribution manifest configuration."""
    problems = []
    try:
        json.loads(LIBRARY_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problems.append("library.json: %s" % exc)
    props = LIBRARY_PROPERTIES.read_text(encoding="utf-8") if LIBRARY_PROPERTIES.exists() else ""
    if "version=" not in props:
        problems.append("library.properties: no version")
    if problems:
        return FAIL, "; ".join(problems)
    return PASS, "library.json valid; library.properties has version"


def cmd_test():
    """Run the complete verification and compilation suite."""
    _, overall = run_full_test_suite(write_report=True)
    if overall != PASS:
        die("test suite did not fully pass (overall: %s); see testResults.md" % overall)
    info("testResults.md updated. Overall: PASS")


def cmd_package():
    """Generate and validate the clean distribution packages."""
    version = read_prog_version()
    checks = generate_packages(version)
    print_checks(checks, title="Generated packages")
    if any(check.status == FAIL for check in checks):
        die("package generation or validation failed")
    info("Packages generated and validated. dist/ is git-ignored; nothing was committed.")


def cmd_prepare(target):
    """Full release preparation without tagging or publishing."""
    if not is_valid_semver(target):
        die("'%s' is not a valid X.Y.Z version" % target)

    tag = "v%s" % target
    info("Preparing parserDSMR %s" % target)
    info("")

    # 1-2. Validate and check existing tags / published versions.
    if git_local_tag_exists(tag) or tag in git_remote_tags():
        die("tag %s already exists; refusing to prepare a published version" % tag)
    state = channel_publication_state(target)
    published = [name for name, value in state.items() if value == "PUBLISHED"]
    if published:
        die("version %s is already published on: %s" % (target, ", ".join(published)))

    # 3-4. Synchronize versions and regenerate shared sources.
    info("Step 1/8: synchronising version fields ...")
    changed = []
    sync_version_fields(target, changed)
    for change in changed:
        info("  %s" % change)

    # 5-6. Run all mandatory tests and record the report.
    info("")
    info("Step 2/8: running the full test suite ...")
    _, overall = run_full_test_suite(write_report=True)
    if overall != PASS:
        die("tests did not pass (overall: %s); preparation stopped" % overall)

    # 7-8. Generate and validate the distribution packages.
    info("")
    info("Step 3/8: generating and validating distribution packages ...")
    package_checks = generate_packages(target)
    print_checks(package_checks)
    if any(check.status == FAIL for check in package_checks):
        die("package validation failed; preparation stopped")

    info("")
    info("Preparation complete for version %s." % target)
    info("")
    info("Next steps (the normal GitHub workflow):")
    info("  1. Review the changes:  git diff")
    info("  2. Review test results: testResults.md")
    info("  3. Commit and push, open a PR, and merge it into main.")
    info("  4. Wait for GitHub CI to pass on the merged commit.")
    info("  5. Verify readiness:    python3 scripts/publish.py --publish --dry-run")
    info("  6. Publish explicitly:  python3 scripts/publish.py --publish")
    info("")
    info("No tag was created and nothing was published.")


def cmd_publish(dry_run=False):
    """Preflight, confirm, then create and push the release tag only."""
    version = read_prog_version()
    if not is_valid_semver(version):
        die("PROG_VERSION '%s' is not a valid X.Y.Z version" % version)

    info("Publication preflight for version %s%s" % (version, " (dry run)" if dry_run else ""))
    info("================================================================")
    checks = publication_prerequisites(version)
    print_checks(checks)

    if not prerequisites_pass(checks):
        failed = [c.name for c in checks if c.status == FAIL]
        unavailable = [c.name for c in checks if c.status == UNAVAILABLE]
        info("")
        if failed:
            info("Aborting: failed prerequisite(s): %s" % ", ".join(failed))
        if unavailable:
            info("Aborting: unverifiable prerequisite(s): %s" % ", ".join(unavailable))
            info("An unverifiable prerequisite blocks publication. Fix the tooling or")
            info("network condition, or verify the state manually on the registry and")
            info("on GitHub, then retry.")
        info("")
        info("See publish.md (Troubleshooting) for how to resolve each item.")
        sys.exit(1)

    print_publication_summary(version, checks)

    if dry_run:
        info("")
        info("Dry run: all prerequisites pass. Nothing was created, pushed or published.")
        info("A real run would create and push the tag v%s for commit %s." % (version, git_head_commit()))
        return

    info("")
    if not confirm_publication(version):
        info("Publication cancelled (no exact confirmation received). Nothing was changed.")
        sys.exit(0)

    # Confirmed. Re-verify the .development marker state immediately before
    # creating the tag: the official release tag must never point at a commit
    # containing the marker (Arduino Library Registry protection).
    if DEVELOPMENT_MARKER.exists():
        die(".development marker reappeared before publication; "
            "refusing to create the official tag")

    tagged_commit = git_head_commit()
    tag = "v%s" % version
    code, output = git("tag", tag)
    if code != 0:
        die("git tag %s failed: %s" % (tag, output))
    code, output = git("push", "origin", tag)
    if code != 0:
        die("git push %s failed: %s (the tag exists locally; do NOT delete a remote tag "
            "to retry — investigate first)" % (tag, output))

    # Restore the .development marker for continued development and push main
    # so the repository returns to its normal development state. The official
    # tag is already on GitHub at this point; a failed restore must be
    # reported loudly but does not stop the publication pipeline.
    restore_ok = True
    DEVELOPMENT_MARKER.write_text("", encoding="utf-8")
    code, output = git("add", ".development")
    if code != 0:
        restore_ok = False
        info("WARNING: git add .development failed: %s" % output)
    if restore_ok:
        code, output = git("commit", "-m", "Restore .development marker for development")
        if code != 0:
            restore_ok = False
            info("WARNING: committing the .development restore failed: %s" % output)
    if restore_ok:
        code, output = git("push", "origin", "main")
        if code != 0:
            restore_ok = False
            info("WARNING: pushing main after the marker restore failed: %s" % output)
    if not restore_ok:
        info("")
        info("The official tag %s is pushed and publication proceeds, but the" % tag)
        info(".development marker restore exists locally only. Push main (or")
        info("restore the empty .development file through a PR) to return the")
        info("repository to its normal development state.")

    info("")
    info("Tag %s pushed for commit %s." % (tag, tagged_commit))
    info("GitHub Actions is now publishing to the ESP Component Registry and the")
    info("PlatformIO Registry, and will create the GitHub Release when both succeed.")
    info("The Arduino Library Manager indexes the tag within about an hour.")
    info("")
    info("Monitor the publication:")
    info("  gh run list --workflow release.yml --limit 1")
    info("  gh run watch")
    info("  https://github.com/mrWheel/parserDSMR/actions/workflows/release.yml")
    info("")
    info("If a channel fails, do not re-tag. Use `publish.py --resume %s` to inspect" % version)
    info("and safely continue the failed steps. See publish.md (Recovery).")


def cmd_resume(target, dry_run=False):
    """Inspect a partially published official release and recover it safely.

    This is the normal entry point for recovering a partially published
    official release. It resolves the exact commit referenced by the release
    tag (never the current main HEAD), inspects the original release workflow
    run and every registry, prints a complete recovery plan, and — after the
    exact RESUME X.Y.Z confirmation — dispatches the recovery workflow. The
    recovery workflow runs the current, corrected publication logic against
    the exact source of the release tag, publishes only confirmed-missing
    package versions, and preserves the release tag and any existing GitHub
    Release. The workflow continues automatically after the exact local
    confirmation.

    With dry_run=True this is a strictly read-only inspection: nothing is
    dispatched, created, pushed or modified.
    """
    if not is_valid_semver(target):
        die("'%s' is not a valid X.Y.Z version" % target)

    tag = "v%s" % target
    info("Recovery inspection for %s%s" % (tag, " (dry run)" if dry_run else ""))
    info("===============================")

    if not gh_available():
        die("gh not on PATH; recovery requires the GitHub CLI")

    # --- 1. Resolve the release tag. -------------------------------------
    # The recovery always works from the commit referenced by the release
    # tag, never from the current HEAD of main. Local and remote tags must
    # agree; a disagreement aborts with a diagnostic instead of guessing.
    local_commit = git_tag_commit(tag) if git_local_tag_exists(tag) else None
    remote_commit = git_remote_tag_commit(tag)

    if local_commit is None and remote_commit is None:
        info("Tag %s does not exist locally or remotely." % tag)
        info("Nothing was pushed for this version; there is no release to recover.")
        info("If preparation is complete, run `publish.py --publish` instead.")
        return

    if local_commit is not None and remote_commit is not None and local_commit != remote_commit:
        info("BLOCKED: local tag %s points at %s but the remote tag points at %s."
             % (tag, local_commit, remote_commit))
        info("Local and remote tags disagree; recovery refuses to guess which commit")
        info("is the official release. Reconcile the tags manually first (fetch the")
        info("remote tag or repair the local tag). This tool never moves, deletes or")
        info("force-pushes an existing tag.")
        sys.exit(1)

    if remote_commit is None:
        info("Tag %s exists locally but was never pushed to GitHub." % tag)
        info("Nothing was published for this version; there is no release to recover.")
        info("Push the tag through the normal publication flow instead, or investigate")
        info("manually. See publish.md (Recovery).")
        sys.exit(1)

    release_commit = remote_commit

    # --- 2. Locate the original release workflow run. ---------------------
    # Matched by the exact tag commit and the push event; never by the HEAD of
    # main. Multiple runs are handled deterministically: the most recent one
    # is used and the others are reported.
    runs = gh_release_runs_for_commit(release_commit)
    original_run = None
    if runs:
        original_run = runs[-1]
        if len(runs) > 1:
            info("Found %d release workflow runs for commit %s; using the most"
                 " recent (#%s)." % (len(runs), release_commit[:12], original_run["databaseId"]))
    else:
        info("No release workflow run found for the tagged commit %s." % release_commit)
        info("This is not blocking: the recovery workflow re-validates everything")
        info("itself from the tagged source.")

    compat_status, compat_detail = gh_historical_workflow_compatibility(release_commit)

    # --- 3. Inspect the tagged source tree. -------------------------------
    version_problems = tag_tree_version_problems(release_commit, target)
    marker_present = tag_tree_has_development_marker(release_commit)

    # --- 4. Inspect every registry and the GitHub Release. ----------------
    state = channel_publication_state(target)
    release_exists, release_url = gh_release_exists(tag)

    # --- 5. Build the recovery plan. --------------------------------------
    esp_action = {"NOT_PUBLISHED": "WOULD PUBLISH",
                  "PUBLISHED": "SKIP (already published)",
                  UNKNOWN_STATE: "BLOCKED (registry unavailable)"}[state["espressif"]]
    pio_action = {"NOT_PUBLISHED": "WOULD PUBLISH",
                  "PUBLISHED": "SKIP (already published)",
                  UNKNOWN_STATE: "BLOCKED (registry unavailable)"}[state["platformio"]]
    if state["arduino"] == "PUBLISHED":
        arduino_action = "SKIP (already indexed by the Library Manager)"
    elif state["arduino"] == "NOT_PUBLISHED":
        arduino_action = "REPORT (not indexed yet; the Library Manager indexes the tag externally)"
    else:
        arduino_action = "REPORT (index status could not be verified)"
    if release_exists is True:
        release_action = "SKIP (preserve the existing GitHub Release)"
    elif release_exists is False:
        release_action = "WOULD CREATE"
    else:
        release_action = "BLOCKED (GitHub Release status could not be verified)"

    blocked = []
    if state["espressif"] == UNKNOWN_STATE:
        blocked.append("ESP Component Registry could not be queried; absence cannot be confirmed")
    if state["platformio"] == UNKNOWN_STATE:
        blocked.append("PlatformIO Registry could not be queried or is inconclusive; absence cannot be confirmed")
    if release_exists is None:
        blocked.append("the GitHub Release status could not be verified")
    if version_problems:
        blocked.append("version fields in the tagged tree disagree with %s: %s"
                       % (target, "; ".join(version_problems)))
    if marker_present:
        blocked.append("the .development marker is present in the tagged tree; an official release tag must never carry it")

    will_publish = esp_action == "WOULD PUBLISH" or pio_action == "WOULD PUBLISH"
    will_create = release_action == "WOULD CREATE"

    info("")
    info("Release recovery plan")
    info("=====================")
    info("")
    info("Requested version:        %s" % target)
    info("Release tag:              %s" % tag)
    info("Release commit:           %s" % release_commit)
    info("Local tag commit:         %s" % (local_commit or "tag not present locally"))
    info("Remote tag commit:        %s" % remote_commit)
    info("Current branch:           %s" % (git_current_branch() or "?"))
    info("Current main HEAD:        %s (never packaged by recovery)"
         % (git_head_commit() or "?"))
    info("Original workflow run:    %s"
         % (("#%s" % original_run["databaseId"]) if original_run else "not found"))
    if original_run:
        info("Original conclusion:      %s" % original_run["conclusion"])
    info("Historical workflow:      %s (%s)" % (compat_status, compat_detail))
    info("")
    info("Registry and release status:")
    # An unreachable or inconclusive registry is reported with the literal
    # UNAVAILABLE state so the dry-run vocabulary is unambiguous.
    def display_state(value):
        return "UNAVAILABLE" if value == UNKNOWN_STATE else value

    info("  ESP Component Registry:   %-14s %s"
         % (display_state(state["espressif"]), esp_action))
    info("  PlatformIO Registry:      %-14s %s"
         % (display_state(state["platformio"]), pio_action))
    info("  Arduino Library Manager:  %-14s %s"
         % (display_state(state["arduino"]), arduino_action))
    release_display = ("PUBLISHED" if release_exists
                       else ("NOT_PUBLISHED" if release_exists is False else "UNAVAILABLE"))
    info("  GitHub Release:           %-14s %s" % (release_display, release_action))
    if release_exists is True and release_url:
        info("  GitHub Release URL:       %s" % release_url)
    info("")
    info("Publication steps that will be skipped: already published package")
    info("versions (never overwritten) and an existing GitHub Release (preserved")
    info("with its notes and assets). Publication steps that will be executed:")
    if will_publish or will_create:
        if esp_action == "WOULD PUBLISH":
            info("  - publish ESP Component Registry version %s" % target)
        if pio_action == "WOULD PUBLISH":
            info("  - publish PlatformIO Registry version %s" % target)
        if will_create:
            info("  - create the GitHub Release for %s" % tag)
    else:
        info("  - none (everything is already published)")
    if blocked:
        info("")
        info("Blocking conditions:")
        for reason in blocked:
            info("  - %s" % reason)
    info("")
    info("Required owner authorization: exact RESUME %s confirmation in publish.py." % target)
    info("No later GitHub approval is required. The release tag is preserved untouched.")

    if not blocked and not will_publish and not will_create:
        info("")
        info("All publication steps are already complete.")
        info("No recovery is necessary for %s." % tag)
        return

    if dry_run:
        info("")
        info("Dry run: nothing was dispatched, created, pushed or published.")
        if not blocked and (will_publish or will_create):
            info("A real run would show this plan again, require the exact confirmation,")
            info("and then dispatch the recovery workflow for %s." % tag)
        elif blocked:
            info("A real run would refuse to dispatch while the blocking conditions above")
            info("remain.")
        return

    if blocked:
        info("")
        info("Recovery is BLOCKED: resolve the blocking condition(s) above first.")
        info("See publish.md (Recovery) for what to do when recovery is blocked.")
        sys.exit(1)

    info("")
    if not confirm_resume(target):
        info("Recovery cancelled. Nothing was changed or dispatched.")
        sys.exit(0)

    # Revalidate the recovery workflow availability right before dispatch.
    workflow_status, workflow_detail = gh_recovery_workflow_available()
    if workflow_status != PASS:
        die("the recovery workflow is not available on main (%s); merge the recovery"
            " workflow change into main first. See publish.md (Recovery)." % workflow_detail)

    ok, result = gh_dispatch_recovery(target)
    if not ok:
        die("could not dispatch the recovery workflow: %s" % result)

    info("")
    info("Recovery workflow dispatched for %s." % tag)
    info("Workflow run: %s%s" % (ACTIONS_RUNS_URL, result))
    info("Workflows:    https://github.com/mrWheel/parserDSMR/actions/workflows/%s"
         % RECOVERY_WORKFLOW)
    info("")
    info("No further GitHub approval is required. The recovery continues")
    info("automatically after this confirmation, publishes only confirmed-missing")
    info("packages from the exact source of %s, and preserves the existing tag" % tag)
    info("and GitHub Release.")


def confirm_resume(target):
    """Require an exact confirmation before any recovery action."""
    info("You are about to recover parserDSMR %s." % target)
    info("")
    info("This dispatches the recovery workflow on GitHub Actions. It republishes")
    info("only confirmed-missing packages from the exact source of the release tag,")
    info("never recreates or moves the tag, and preserves an existing GitHub")
    info("Release. The run continues automatically after this confirmation.")
    expected = "RESUME %s" % target
    info("")
    info("Type %s to continue:" % expected)
    try:
        answer = input("")
    except (EOFError, KeyboardInterrupt):
        return False
    return (answer or "").strip() == expected


# ---------------------------------------------------------------------------
# Help
# ---------------------------------------------------------------------------

HELP_EPILOG = """\
COMMANDS
  (no arguments)          Show this help. Changes nothing.
  --status                Read-only repository and registry status report.
  --check                 Read-only release-readiness verification (PASS/FAIL/UNAVAILABLE).
  --sync                  Synchronize all version fields with the current PROG_VERSION.
  --version X.Y.Z         Synchronize all version fields with an explicit version.
  --test                  Run the full test suite and update testResults.md.
  --package               Generate and validate the clean distribution packages.
  --prepare X.Y.Z         Full preparation: sync, test, package, validate, summarize.
  --publish               Preflight, confirm, then create and push the release tag.
  --publish --dry-run     Run the publication preflight without any side effect.
  --resume X.Y.Z          Recover a partially published release: inspect, plan,
                          confirm, then dispatch the recovery workflow.
  --resume X.Y.Z --dry-run
                          Read-only recovery inspection; prints the full plan
                          and the actions a real run would take.

WHAT EACH COMMAND DOES
  Command            Modifies files            Runs tests   Creates packages   GitHub         Publishes
  --status          no                         no           no                 read           no
  --check           no                         no           no (temp only)     read           no
  --sync            version files              no           no                 no             no
  --version         version files              no           no                 no             no
  --test            testResults.md             yes          no                 no             no
  --package         dist/ (ignored)            no           yes                no             no
  --prepare         version+results, marker    yes          yes                no             no
                    removed, PROG_BUILD=0
  --publish         tag, then marker restore   no           validate           push tag+main  yes*
  --publish --dry-run nothing                  no           validate           read           no
  --resume          nothing                    no           no                 dispatch       recovery**
  --resume --dry-run nothing                   no           no                 read           no

  * --publish is the only command that can start a release, and only after every
    prerequisite passes and the owner types the exact confirmation. It pushes a
    tag; GitHub Actions performs the actual registry uploads.
  ** --resume is the entry point for recovering a partially published official
    release. It never re-tags, never republishes an existing version and never
    touches the release tag or an existing GitHub Release.

RECOVERY (partially published releases)
  --resume X.Y.Z resolves the exact commit referenced by the release tag
  (never the current main HEAD), inspects the original release workflow run
  and every registry, and prints a complete recovery plan. After the exact
  confirmation RESUME X.Y.Z it dispatches the recovery workflow
  (.github/workflows/recover-release.yml), which runs the current, corrected
  publication logic against the exact source of the release tag. It publishes
  only confirmed-missing package versions, skips (never overwrites) versions
  that are already published, preserves an existing GitHub Release, and
  continues automatically after this confirmation. The workflow URL is
  displayed after dispatch. If everything is already published, --resume
  reports that no recovery is necessary and dispatches nothing.

  --resume X.Y.Z --dry-run performs the same read-only inspection without
  dispatching, confirming or changing anything. Its output uses the states
  PASS, FAIL, UNAVAILABLE, SKIP, WOULD PUBLISH, WOULD CREATE and BLOCKED.
  A real run revalidates everything; it never trusts a previous dry run.

  When recovery is blocked (unreachable registry, disagreeing local/remote
  tags, inconsistent tagged source, ...), --resume reports the blocking
  conditions and does nothing. See publish.md (Recovery).

MARKER AND BUILD-NOTE HANDLING
  Version preparation (--prepare/--version with a new version) resets PROG_BUILD
  to 0 and removes the .development marker, so the official release tag never
  points at a commit containing it (Arduino Library Registry protection).
  --publish refuses to tag while the marker is present and restores it after
  the tag push. A PROG_BUILD increment that reaches main creates a GitHub
  development build pre-release (scripts/build_release.py, Build release
  workflow) — never a registry publication.

RECOMMENDED ORDER (new official release)
  1. python3 scripts/publish.py --status
  2. python3 scripts/publish.py --prepare 1.0.2
  3. Review, commit, open a PR, merge into main; wait for CI.
  4. python3 scripts/publish.py --publish --dry-run
  5. python3 scripts/publish.py --publish
  6. python3 scripts/publish.py --status

RECOMMENDED ORDER (recovering a partially published release)
  1. python3 scripts/publish.py --status
  2. python3 scripts/publish.py --resume 1.0.1 --dry-run
  3. python3 scripts/publish.py --resume 1.0.1     # type: RESUME 1.0.1
  4. Monitor the displayed workflow URL; no second approval is required.
  5. python3 scripts/publish.py --status

PREREQUISITES
  Tests:    idf.py (ESP-IDF terminal), arduino-cli, arduino-lint, pio ($PIO).
  Publish:  gh authenticated with push rights and repository admin rights;
            the ESPIDF_COMPONENT_REGISTRY_TOKEN and PLATFORMIO_AUTH_TOKEN secrets
            configured; the production environment free of manual approval gates.
  Recover:  gh authenticated with workflow-dispatch rights; the recovery
            workflow merged into main.

FULL EXAMPLE (publishing a patch release)
  python3 scripts/publish.py --prepare 1.0.2
  git add -A && git commit -m "Prepare release v1.0.2"
  git push -u origin issue12-release-1.0.2   # open a PR, review, merge into main
  python3 scripts/publish.py --publish --dry-run
  python3 scripts/publish.py --publish        # type: PUBLISH 1.0.2

See publish.md in the repository root for the complete guide.
"""


def build_parser():
    parser = argparse.ArgumentParser(
        prog="publish.py",
        description="parserDSMR publishing workflow: prepare, verify and explicitly "
                    "authorise releases. Never publishes automatically.",
        epilog=HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--status", action="store_true",
                        help="read-only status report (branch, versions, tags, registries, readiness)")
    parser.add_argument("--check", action="store_true",
                        help="read-only release-readiness verification")
    parser.add_argument("--sync", action="store_true",
                        help="synchronize all version fields with the current PROG_VERSION")
    parser.add_argument("--version", metavar="X.Y.Z",
                        help="synchronize all version fields with an explicit version")
    parser.add_argument("--test", action="store_true",
                        help="run the full test suite and update testResults.md")
    parser.add_argument("--package", action="store_true",
                        help="generate and validate the clean distribution packages")
    parser.add_argument("--prepare", metavar="X.Y.Z",
                        help="full release preparation (sync, test, package, validate)")
    parser.add_argument("--publish", action="store_true",
                        help="preflight, confirm, then create and push the release tag")
    parser.add_argument("--dry-run", action="store_true",
                        help="with --publish or --resume: run without any side effect")
    parser.add_argument("--resume", metavar="X.Y.Z",
                        help="recover a partially published release: inspect, plan, "
                             "confirm, then dispatch the recovery workflow")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    actions = [
        args.status, args.check, args.sync, args.version is not None,
        args.test, args.package, args.prepare is not None, args.publish,
        args.resume is not None,
    ]
    if args.dry_run and not (args.publish or args.resume is not None):
        parser.error("--dry-run is only meaningful with --publish or --resume")

    if not any(actions):
        parser.print_help()
        return 0

    selected = sum(1 for action in actions if action)
    if selected > 1:
        parser.error("choose exactly one command")

    os.chdir(REPO)

    if args.status:
        cmd_status()
    elif args.check:
        cmd_check()
    elif args.sync:
        cmd_sync()
    elif args.version is not None:
        cmd_version(args.version)
    elif args.test:
        cmd_test()
    elif args.package:
        cmd_package()
    elif args.prepare is not None:
        cmd_prepare(args.prepare)
    elif args.publish:
        cmd_publish(dry_run=args.dry_run)
    elif args.resume is not None:
        cmd_resume(args.resume, dry_run=args.dry_run)

    return 0


if __name__ == "__main__":
    sys.exit(main())