#!/usr/bin/env python3
# parserDSMR - development build release tool
# Date: 2026-12-21 · Build: 1
#
# One program for the GitHub-only development build releases that accompany
# the official parserDSMR releases (see issue #16 and publish.md, section 8).
#
# MODES
#   (default) --before <sha> --after <sha>
#       The push-to-main flow used by .github/workflows/build-release.yml.
#       Compares PROG_VERSION and PROG_BUILD in
#       components/parserDSMR/src/dsmr_parser.c between the two commits. When
#       PROG_BUILD was explicitly incremented (and PROG_VERSION did not
#       change), verifies the development safeguards and creates one GitHub
#       development build release:
#         Git tag:       vX.Y.Z-build-N   (N = the new PROG_BUILD value)
#         Release title: vX.Y.Z - Build N
#       The release is a GitHub pre-release; it never replaces the latest
#       official stable release.
#   --classify <tag>
#       Prints "official", "development-build" or "invalid" for a tag.
#       release.yml uses this to keep the official publication pipeline
#       restricted to strict vX.Y.Z tags.
#   --cleanup <X.Y.Z>
#       Deletes the development build releases and Git tags whose base
#       version is strictly older than X.Y.Z. Official releases and official
#       tags are never deleted. release.yml runs this after an official
#       publication has completed successfully.
#
# SAFETY PROPERTIES
#   - A build release is only created when PROG_BUILD was explicitly
#     incremented and the change reached main; normal commits do nothing.
#   - The .development marker file must exist on the tagged commit, and the
#     official package version metadata (library.properties, library.json,
#     the component manifest and the example manifests) must still match
#     PROG_VERSION. A PROG_BUILD increment never carries changed version
#     metadata. Any violation aborts before a tag or release is created
#     (Arduino Library Registry protection).
#   - An existing build tag or release is never overwritten or moved; it is
#     reported and skipped, so the workflow is idempotent and safe to rerun.
#   - Cleanup only ever deletes tags matching the strict build pattern
#     vX.Y.Z-build-N with a base version older than the given version.
#
# This tool never publishes to the ESP Component Registry, the PlatformIO
# Registry or the Arduino Library Registry. It uses the GitHub CLI (gh)
# authenticated with the workflow's GITHUB_TOKEN (contents: write).

import argparse
import json
import re
import shutil
import subprocess
import sys

REPO_SLUG = "mrWheel/parserDSMR"
PARSER_C_PATH = "components/parserDSMR/src/dsmr_parser.c"
DEVELOPMENT_MARKER = ".development"
COMPONENT_DIR = "components/parserDSMR"

# A release version is exactly X.Y.Z with no leading zeros and no suffix.
SEMVER_RE = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
# An official release tag is exactly vX.Y.Z.
OFFICIAL_TAG_RE = re.compile(r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
# A development build tag is vX.Y.Z-build-N.
BUILD_TAG_RE = re.compile(
    r"^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)-build-(0|[1-9][0-9]*)$")

# The authoritative declarations in dsmr_parser.c.
PROG_VERSION_DECL_RE = re.compile(r'^static const char \*PROG_VERSION = "v([0-9.]+)"', re.M)
PROG_BUILD_DECL_RE = re.compile(r"^static const uint32_t PROG_BUILD = ([0-9]+)", re.M)

# Official package version metadata that a PROG_BUILD increment must never
# modify. Each entry is (repository path, regex with one group, display name).
VERSION_METADATA = [
    ("library.properties", re.compile(r"^version=([0-9.]+)$", re.M), "library.properties"),
    ("library.json", re.compile(r'"version": "([0-9.]+)"'), "library.json"),
    ("components/parserDSMR/idf_component.yml",
     re.compile(r'^version: "([0-9.]+)"', re.M), "idf_component.yml"),
]
EXAMPLE_MANIFEST_GLOB = COMPONENT_DIR + "/examples/*/main/idf_component.yml"
EXAMPLE_MANIFEST_RE = re.compile(r'"\^([0-9.]+)"')


# ---------------------------------------------------------------------------
# Patchable primitives (tests replace run_command; production uses the real one)
# ---------------------------------------------------------------------------

def run_command(command, cwd=None):
    """Run a command and return (returncode, combined output). Never raises."""
    try:
        proc = subprocess.run(
            command, cwd=cwd, capture_output=True, text=True,
        )
    except FileNotFoundError:
        return 127, "command not found: %s\n" % command[0]
    except OSError as exc:
        return 127, "could not run %s: %s" % (command[0], exc)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def info(message):
    print(message, flush=True)


def die(message, code=1):
    print("error: %s" % message, file=sys.stderr, flush=True)
    sys.exit(code)


def gh_available():
    return shutil.which("gh") is not None


# ---------------------------------------------------------------------------
# Pure classification and naming helpers
# ---------------------------------------------------------------------------

def is_valid_semver(version):
    return bool(SEMVER_RE.match(version or ""))


def is_official_tag(tag):
    return bool(OFFICIAL_TAG_RE.match(tag or ""))


def is_build_tag(tag):
    return bool(BUILD_TAG_RE.match(tag or ""))


def classify_tag(tag):
    """Return "official", "development-build" or "invalid" for a tag name."""
    if is_official_tag(tag):
        return "official"
    if is_build_tag(tag):
        return "development-build"
    return "invalid"


def build_tag_name(version, build):
    """Return the Git tag for development build N of version X.Y.Z."""
    return "v%s-build-%d" % (version, build)


def build_release_title(version, build):
    """Return the GitHub release title for development build N."""
    return "v%s - Build %d" % (version, build)


def version_key(version):
    return tuple(int(part) for part in version.split("."))


def build_tag_base_version(tag):
    """Return the X.Y.Z base version of a build tag, or None."""
    match = BUILD_TAG_RE.match(tag or "")
    if not match:
        return None
    return "%s.%s.%s" % match.groups()[:3]


def stale_build_tag(tag, current_version):
    """True when tag is a build tag of a version older than current_version."""
    base = build_tag_base_version(tag)
    if base is None or not is_valid_semver(current_version):
        return False
    return version_key(base) < version_key(current_version)


def parse_prog_version(text):
    """Return the PROG_VERSION X.Y.Z string declared in dsmr_parser.c text."""
    match = PROG_VERSION_DECL_RE.search(text or "")
    return match.group(1) if match else None


def parse_prog_build(text):
    """Return the integer PROG_BUILD declared in dsmr_parser.c text."""
    match = PROG_BUILD_DECL_RE.search(text or "")
    return int(match.group(1)) if match else None


# ---------------------------------------------------------------------------
# Git and GitHub access (all through run_command; all read-only except the
# explicitly named create/delete functions)
# ---------------------------------------------------------------------------

def git_show(path, rev):
    """Return (ok, content) for a file at a revision."""
    code, output = run_command(["git", "show", "%s:%s" % (rev, path)])
    return code == 0, output


def file_exists_at(rev, path):
    """True when path exists in the tree of revision rev."""
    code, _ = run_command(["git", "cat-file", "-e", "%s:%s" % (rev, path)])
    return code == 0


def tag_exists(tag):
    """True when the tag exists on GitHub."""
    code, _ = run_command(["gh", "api", "repos/%s/git/ref/tags/%s" % (REPO_SLUG, tag)])
    return code == 0


def create_tag(tag, sha):
    """Create the tag on GitHub pointing at sha. Returns (rc, output)."""
    return run_command(["gh", "api", "repos/%s/git/refs" % REPO_SLUG,
                        "-f", "ref=refs/tags/%s" % tag, "-f", "sha=%s" % sha])


def release_exists(tag):
    """True when a GitHub release exists for the tag."""
    code, _ = run_command(["gh", "api", "repos/%s/releases/tags/%s" % (REPO_SLUG, tag)])
    return code == 0


def create_release(tag, title):
    """Create the GitHub pre-release. Returns (rc, output)."""
    return run_command(["gh", "release", "create", tag,
                        "--title", title, "--prerelease", "--generate-notes"])


def list_releases():
    """Return (ok, releases) — the GitHub release list as parsed JSON."""
    code, output = run_command(["gh", "api", "repos/%s/releases" % REPO_SLUG, "--paginate"])
    if code != 0:
        return False, output
    try:
        return True, json.loads(output)
    except ValueError:
        return False, "could not parse the release list"


def list_tags():
    """Return (ok, refs) — the Git tag refs as parsed JSON."""
    code, output = run_command(["gh", "api", "repos/%s/git/refs/tags" % REPO_SLUG, "--paginate"])
    if code != 0:
        return False, output
    try:
        return True, json.loads(output)
    except ValueError:
        return False, "could not parse the tag list"


def delete_release_and_tag(tag):
    """Delete a GitHub release together with its tag. Returns (rc, output)."""
    return run_command(["gh", "release", "delete", tag, "--cleanup-tag", "-y"])


def delete_tag(tag):
    """Delete a Git tag ref on GitHub. Returns (rc, output)."""
    return run_command(["gh", "api", "-X", "DELETE",
                        "repos/%s/git/refs/tags/%s" % (REPO_SLUG, tag)])


# ---------------------------------------------------------------------------
# Safeguard verification
# ---------------------------------------------------------------------------

def version_metadata_problems(rev, version):
    """Return the list of version metadata fields that disagree with version.

    A PROG_BUILD increment must never modify the official package version
    metadata, so at the build commit every manifest must still match
    PROG_VERSION exactly.
    """
    problems = []
    for path, pattern, name in VERSION_METADATA:
        ok, content = git_show(path, rev)
        if not ok:
            problems.append("cannot read %s at %s" % (name, rev[:12]))
            continue
        match = pattern.search(content)
        if not match:
            problems.append("cannot read a version from %s" % name)
        elif match.group(1) != version:
            problems.append("%s says %s but PROG_VERSION says %s" % (name, match.group(1), version))

    # The ESP-IDF example manifests reference the published component as ^X.Y.Z.
    code, output = run_command(["git", "ls-files", "-z", EXAMPLE_MANIFEST_GLOB])
    if code == 0:
        for manifest in output.split("\0"):
            if not manifest:
                continue
            ok, content = git_show(manifest, rev)
            if not ok:
                problems.append("cannot read %s at %s" % (manifest, rev[:12]))
                continue
            match = EXAMPLE_MANIFEST_RE.search(content)
            if not match:
                problems.append("cannot read a version from %s" % manifest)
            elif match.group(1) != version:
                problems.append("%s says ^%s but PROG_VERSION says %s"
                                % (manifest, match.group(1), version))
    return problems


def verify_safeguards(rev, version):
    """Return the list of safeguard violations for a candidate build commit."""
    problems = []
    if not file_exists_at(rev, DEVELOPMENT_MARKER):
        problems.append(
            "the %s marker file is missing at %s; development build tags must "
            "point at a commit that contains it (Arduino Library Registry "
            "protection)" % (DEVELOPMENT_MARKER, rev[:12]))
    problems.extend(version_metadata_problems(rev, version))
    return problems


# ---------------------------------------------------------------------------
# Mode: build release on a push to main
# ---------------------------------------------------------------------------

def cmd_build(before, after):
    """Create the development build release when PROG_BUILD was incremented."""
    if not gh_available():
        die("gh not on PATH; the build release workflow requires the GitHub CLI")

    zero = "0" * 40
    if not before or not after or before == zero or after == zero:
        info("No comparable commit pair (before=%r, after=%r); "
             "no build release created." % (before, after))
        return 0

    ok, old_source = git_show(PARSER_C_PATH, before)
    if not ok:
        die("cannot read %s at %s" % (PARSER_C_PATH, before[:12]))
    ok, new_source = git_show(PARSER_C_PATH, after)
    if not ok:
        die("cannot read %s at %s" % (PARSER_C_PATH, after[:12]))

    old_version, old_build = parse_prog_version(old_source), parse_prog_build(old_source)
    new_version, new_build = parse_prog_version(new_source), parse_prog_build(new_source)
    if old_version is None or new_version is None:
        die("cannot parse PROG_VERSION from %s" % PARSER_C_PATH)
    if old_build is None or new_build is None:
        die("cannot parse PROG_BUILD from %s" % PARSER_C_PATH)

    if new_version != old_version:
        info("PROG_VERSION changed (v%s -> v%s); version bumps are handled by "
             "the official publication flow and build releases belong to a "
             "single version. No build release created." % (old_version, new_version))
        return 0

    if new_build <= old_build:
        info("PROG_BUILD not incremented (v%s: %d -> %d); no build release "
             "created." % (new_version, old_build, new_build))
        return 0

    problems = verify_safeguards(after, new_version)
    if problems:
        for problem in problems:
            print("safeguard violated: %s" % problem, file=sys.stderr, flush=True)
        die("development build safeguards violated; no tag or release created")

    tag = build_tag_name(new_version, new_build)
    title = build_release_title(new_version, new_build)
    info("PROG_BUILD incremented (v%s: %d -> %d); creating build release %s."
         % (new_version, old_build, new_build, title))

    # The tag: never overwrite or move an existing build tag.
    if tag_exists(tag):
        info("Tag %s already exists; not overwriting or moving it." % tag)
    else:
        code, output = create_tag(tag, after)
        if code != 0:
            die("failed to create tag %s: %s" % (tag, output.strip()))
        info("Created tag %s at %s." % (tag, after[:12]))

    # The release: a GitHub pre-release so the official stable release is
    # never replaced by a development build.
    if release_exists(tag):
        info("Release %s already exists; skipping." % tag)
    else:
        code, output = create_release(tag, title)
        if code != 0:
            die("failed to create release %s: %s" % (tag, output.strip()))
        info("Created GitHub pre-release '%s' (tag %s)." % (title, tag))

    return 0


# ---------------------------------------------------------------------------
# Mode: classify a tag (used by release.yml)
# ---------------------------------------------------------------------------

def cmd_classify(tag):
    """Print the classification of a tag: official, development-build, invalid."""
    info(classify_tag(tag))
    return 0


# ---------------------------------------------------------------------------
# Mode: cleanup of previous development builds
# ---------------------------------------------------------------------------

def cmd_cleanup(current_version):
    """Delete development build releases and tags older than current_version.

    Only tags matching the strict build pattern with a base version strictly
    older than current_version are ever deleted. Official releases and
    official tags are never touched.
    """
    if not gh_available():
        die("gh not on PATH; the cleanup requires the GitHub CLI")
    if not is_valid_semver(current_version):
        die("'%s' is not a valid X.Y.Z version" % current_version)

    ok, releases = list_releases()
    if not ok:
        die("could not list the GitHub releases: %s" % releases)

    failures = []
    deleted = []
    for release in releases:
        tag = release.get("tag_name") or ""
        if not stale_build_tag(tag, current_version):
            continue
        if not is_build_tag(tag):
            # Defensive: stale_build_tag already guarantees the build pattern.
            die("refusing to delete %s; it is not a development build tag" % tag)
        code, output = delete_release_and_tag(tag)
        if code != 0:
            failures.append("release %s: %s" % (tag, output.strip()))
        else:
            deleted.append(tag)

    # Orphan build tags whose release was already gone (or never created).
    ok, refs = list_tags()
    if not ok:
        die("could not list the Git tags: %s" % refs)
    for ref in refs:
        name = (ref.get("ref") or "").split("refs/tags/")[-1]
        if name in deleted or not stale_build_tag(name, current_version):
            continue
        if not is_build_tag(name):
            die("refusing to delete %s; it is not a development build tag" % name)
        code, output = delete_tag(name)
        if code != 0:
            failures.append("tag %s: %s" % (name, output.strip()))
        else:
            deleted.append(name)

    if failures:
        for failure in failures:
            print("cleanup failed: %s" % failure, file=sys.stderr, flush=True)
        die("%d cleanup deletion(s) failed; rerun is safe (idempotent)" % len(failures))

    info("Deleted %d development build release/tag(s) older than v%s."
         % (len(deleted), current_version))
    return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="build_release.py",
        description="parserDSMR development build releases: create the GitHub "
                    "pre-release for a PROG_BUILD increment, classify tags for "
                    "the official release workflow, and clean up build "
                    "releases of older versions. Never publishes to any "
                    "package registry.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--before", metavar="SHA",
                        help="the main commit before the push (with --after)")
    parser.add_argument("--after", metavar="SHA",
                        help="the main commit after the push (with --before)")
    parser.add_argument("--classify", metavar="TAG",
                        help="print official / development-build / invalid for TAG")
    parser.add_argument("--cleanup", metavar="X.Y.Z",
                        help="delete development build releases and tags older "
                             "than X.Y.Z")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.classify is not None:
        return cmd_classify(args.classify)
    if args.cleanup is not None:
        return cmd_cleanup(args.cleanup)
    if args.before or args.after:
        if not args.before or not args.after:
            parser.error("--before and --after must be given together")
        return cmd_build(args.before, args.after)

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())