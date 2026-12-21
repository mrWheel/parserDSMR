#!/usr/bin/env python3
# parserDSMR - automated tests for scripts/build_release.py
# Date: 2026-12-21 · Build: 1
#
# These tests exercise the development build release tool against an isolated
# in-memory GitHub: every external effect is stubbed through run_command. No
# real git command is run, no network access happens, and no tag or release is
# ever created in the production repository. Run with:
#
#     python3 -m unittest discover -s test/publish -v
#
# or:
#
#     python3 test/publish/test_build_release.py
#
import fnmatch
import importlib.util
import io
import json
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BUILD_RELEASE_PY = REPO_ROOT / "scripts" / "build_release.py"

PARSER_C = "components/parserDSMR/src/dsmr_parser.c"
EXAMPLE_MANIFEST = "components/parserDSMR/examples/live_uart/main/idf_component.yml"


def load_build_release():
    """Load scripts/build_release.py as a module named 'build_release'."""
    spec = importlib.util.spec_from_file_location("build_release", BUILD_RELEASE_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeGitHub:
    """In-memory stand-in for the git repository and the GitHub API.

    Routes every run_command call to either the file store (git show,
    git cat-file, git ls-files) or the GitHub store (gh api, gh release).
    """

    def __init__(self, slug):
        self.slug = slug
        self.files = {}          # (rev, path) -> content, or None = missing
        self.tags = {}           # tag -> sha
        self.releases = {}       # tag -> release dict
        self.calls = []          # every command as a list
        self.fail_deletes = set()  # tags whose deletion must fail
        self._next_id = 100

    # -- state helpers used by the tests ---------------------------------
    def set_file(self, rev, path, content):
        self.files[(rev, path)] = content

    def remove_file(self, rev, path):
        self.files[(rev, path)] = None

    def add_tag(self, tag, sha):
        self.tags[tag] = sha

    def add_release(self, tag):
        self._next_id += 1
        self.releases[tag] = {"id": self._next_id, "tag_name": tag}

    # -- the stubbed run_command ------------------------------------------
    def __call__(self, command, cwd=None):
        cmd = list(command)
        self.calls.append(cmd)

        if cmd[:2] == ["git", "show"]:
            rev, _, path = cmd[2].partition(":")
            content = self.files.get((rev, path))
            if content is None:
                return 128, "fatal: path '%s' does not exist in '%s'" % (path, rev)
            return 0, content

        if cmd[:2] == ["git", "cat-file"] and cmd[2:3] == ["-e"]:
            rev, _, path = cmd[3].partition(":")
            return (0 if self.files.get((rev, path)) is not None else 1), ""

        if cmd[:2] == ["git", "ls-files"]:
            pattern = cmd[-1]   # the pathspec is the last argument
            seen = []
            for (_rev, path) in sorted(self.files):
                if path in seen or not fnmatch.fnmatch(path, pattern):
                    continue
                if self.files[(_rev, path)] is not None:
                    seen.append(path)
            return 0, "".join(p + "\0" for p in seen)

        if cmd[:2] == ["gh", "api"]:
            return self._gh_api(cmd)

        if cmd[:2] == ["gh", "release"]:
            return self._gh_release(cmd)

        return 1, "unexpected command: %s" % " ".join(cmd)

    # -- gh api ------------------------------------------------------------
    def _gh_api(self, cmd):
        rest = cmd[2:]
        method = "GET"
        if rest[:1] == ["-X"]:
            method = rest[1]
            rest = rest[2:]
        url = rest[0]
        prefix = "repos/" + self.slug
        if not url.startswith(prefix):
            return 1, "unexpected url %s" % url
        parts = url[len(prefix):].lstrip("/").split("/")

        if method == "DELETE":
            if parts[:3] == ["git", "refs", "tags"]:
                tag = parts[3]
                if tag in self.fail_deletes:
                    return 1, "simulated deletion failure"
                if tag in self.tags:
                    del self.tags[tag]
                    return 0, ""
                return 404, "Not Found"
            return 1, "unexpected DELETE %s" % url

        if "--paginate" in rest:
            if parts[:3] == ["git", "refs", "tags"]:
                return 0, json.dumps([{"ref": "refs/tags/" + t, "object": {"sha": s}}
                                      for t, s in sorted(self.tags.items())])
            if parts == ["releases"]:
                return 0, json.dumps([self.releases[t] for t in sorted(self.releases)])
            return 1, "unexpected list %s" % url

        if "-f" in rest:
            form = dict(kv.split("=", 1) for kv in rest[1:] if "=" in kv)
            ref = form.get("ref", "")
            if ref.startswith("refs/tags/"):
                tag = ref[len("refs/tags/"):]
                self.tags[tag] = form.get("sha", "")
                return 0, json.dumps({"ref": ref})
            return 1, "unexpected create %s" % url

        if parts[:3] == ["git", "ref", "tags"]:
            tag = parts[3]
            if tag in self.tags:
                return 0, json.dumps({"ref": "refs/tags/" + tag,
                                      "object": {"sha": self.tags[tag]}})
            return 404, "Not Found"
        if parts[:2] == ["releases", "tags"]:
            tag = parts[2]
            if tag in self.releases:
                return 0, json.dumps(self.releases[tag])
            return 404, "Not Found"
        return 1, "unexpected GET %s" % url

    # -- gh release ----------------------------------------------------------
    def _gh_release(self, cmd):
        args = cmd[2:]
        if args[:1] == ["create"]:
            tag = args[1]
            if tag in self.releases:
                return 1, "a release already exists for tag %s" % tag
            if tag not in self.tags:
                return 1, "tag %s does not exist" % tag
            self.add_release(tag)
            self.releases[tag]["title"] = args[args.index("--title") + 1] if "--title" in args else ""
            self.releases[tag]["prerelease"] = "--prerelease" in args
            return 0, "created"
        if args[:1] == ["delete"]:
            tag = args[1]
            if tag in self.releases:
                del self.releases[tag]
            if "--cleanup-tag" in args and tag in self.tags:
                if tag in self.fail_deletes:
                    return 1, "simulated deletion failure"
                del self.tags[tag]
            return 0, ""
        return 1, "unexpected gh release invocation"


class BuildReleaseTestBase(unittest.TestCase):
    """Base case: freshly loaded module + in-memory GitHub with a ready repo."""

    BEFORE = "before1234567890abcdef"
    AFTER = "after1234567890abcdef"

    def setUp(self):
        self.br = load_build_release()
        self.gh = FakeGitHub(self.br.REPO_SLUG)

        run_patch = mock.patch.object(self.br, "run_command", self.gh)
        run_patch.start()
        self.addCleanup(run_patch.stop)
        gh_patch = mock.patch.object(self.br, "gh_available", lambda: True)
        gh_patch.start()
        self.addCleanup(gh_patch.stop)

        self.setup_ready_repo()

    # -- repository state ---------------------------------------------------
    def parser_source(self, version, build):
        return ('//-- Date: 2026-12-21 · Build: 13\n'
                'static const char *PROG_VERSION = "v%s";\n'
                'static const uint32_t PROG_BUILD = %d;\n' % (version, build))

    def setup_ready_repo(self):
        """v1.0.1 with PROG_BUILD 0 at BEFORE and PROG_BUILD 1 at AFTER."""
        for rev in (self.BEFORE, self.AFTER):
            self.gh.set_file(rev, PARSER_C, self.parser_source("1.0.1", 0))
            self.gh.set_file(rev, "library.properties", "name=parserDSMR\nversion=1.0.1\n")
            self.gh.set_file(rev, "library.json",
                             json.dumps({"name": "parserDSMR", "version": "1.0.1"}))
            self.gh.set_file(rev, "components/parserDSMR/idf_component.yml",
                             'version: "1.0.1"\n')
            self.gh.set_file(rev, EXAMPLE_MANIFEST,
                             'dependencies:\n  mrwheel/parserDSMR: "^1.0.1"\n')
            self.gh.set_file(rev, ".development", "")
        # The push under test increments PROG_BUILD to 1.
        self.gh.set_file(self.AFTER, PARSER_C, self.parser_source("1.0.1", 1))

    # -- invocation helpers ---------------------------------------------------
    def run_build(self, before=None, after=None):
        before = self.BEFORE if before is None else before
        after = self.AFTER if after is None else after
        out, err = io.StringIO(), io.StringIO()
        code = 0
        try:
            with redirect_stdout(out), redirect_stderr(err):
                self.br.cmd_build(before, after)
        except SystemExit as exc:
            code = exc.code if exc.code is not None else 0
        return code, out.getvalue(), err.getvalue()

    def run_cleanup(self, version):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        try:
            with redirect_stdout(out), redirect_stderr(err):
                self.br.cmd_cleanup(version)
        except SystemExit as exc:
            code = exc.code if exc.code is not None else 0
        return code, out.getvalue(), err.getvalue()

    def tag_create_calls(self):
        return [c for c in self.gh.calls
                if c[:2] == ["gh", "api"] and len(c) > 3 and c[3] == "-f"]


# ===========================================================================
# 1. Version and tag validation (pure functions)
# ===========================================================================

class TestTagPatterns(unittest.TestCase):
    def setUp(self):
        self.br = load_build_release()

    def test_official_tags(self):
        for good in ["v1.0.1", "v0.10.0", "v10.20.30"]:
            self.assertTrue(self.br.is_official_tag(good), good)
        for bad in ["V1.0.1", "v1.0", "v1.0.1-rc1", "v1.0.1-build-1", "1.0.1",
                    "v01.0.1", "v1.0.1 ", ""]:
            self.assertFalse(self.br.is_official_tag(bad), bad)

    def test_build_tags(self):
        for good in ["v1.0.1-build-1", "v10.20.30-build-42"]:
            self.assertTrue(self.br.is_build_tag(good), good)
        for bad in ["v1.0.1", "v1.0.1-rc1", "V1.0.1-build-1", "v1.0.1-build-",
                    "v1.0.1-build-01", "v1.0-build-1", "v1.0.1-Build-1", ""]:
            self.assertFalse(self.br.is_build_tag(bad), bad)

    def test_classify(self):
        self.assertEqual(self.br.classify_tag("v1.0.1"), "official")
        self.assertEqual(self.br.classify_tag("v1.0.1-build-3"), "development-build")
        for bad in ["v1.0.2-rc1", "V1.0.1", "1.0.1", "v1.0"]:
            self.assertEqual(self.br.classify_tag(bad), "invalid", bad)

    def test_build_naming(self):
        self.assertEqual(self.br.build_tag_name("1.0.1", 3), "v1.0.1-build-3")
        self.assertEqual(self.br.build_release_title("1.0.1", 3), "v1.0.1 - Build 3")

    def test_stale_detection(self):
        # Older versions are stale; the current version and official tags are not.
        self.assertTrue(self.br.stale_build_tag("v1.0.0-build-12", "1.1.0"))
        self.assertFalse(self.br.stale_build_tag("v1.1.0-build-1", "1.1.0"))
        self.assertFalse(self.br.stale_build_tag("v1.1.0-build-1", "1.0.0"))
        self.assertFalse(self.br.stale_build_tag("v1.0.0", "1.1.0"))
        self.assertFalse(self.br.stale_build_tag("v1.0.0-rc1", "1.1.0"))
        self.assertFalse(self.br.stale_build_tag("not-a-tag", "1.1.0"))

    def test_parse_declarations(self):
        text = ('static const char *PROG_VERSION = "v1.0.1";\n'
                'static const uint32_t PROG_BUILD = 5;\n')
        self.assertEqual(self.br.parse_prog_version(text), "1.0.1")
        self.assertEqual(self.br.parse_prog_build(text), 5)
        self.assertIsNone(self.br.parse_prog_version("no declaration here"))
        self.assertIsNone(self.br.parse_prog_build("no declaration here"))

    def test_classify_mode_output(self):
        for tag, expected in [("v1.0.1", "official"),
                              ("v1.0.1-build-2", "development-build"),
                              ("v1.0-rc1", "invalid")]:
            out = io.StringIO()
            with redirect_stdout(out):
                code = self.br.main(["--classify", tag])
            self.assertEqual(code, 0)
            self.assertEqual(out.getvalue().strip(), expected)


# ===========================================================================
# 2. Build release creation on a PROG_BUILD increment
# ===========================================================================

class TestBuildFlow(BuildReleaseTestBase):
    def test_increment_creates_tag_and_prerelease(self):
        code, out, _ = self.run_build()
        self.assertEqual(code, 0)
        # Tag: vX.Y.Z-build-N pointing at the pushed commit.
        self.assertIn("v1.0.1-build-1", self.gh.tags)
        self.assertEqual(self.gh.tags["v1.0.1-build-1"], self.AFTER)
        self.assertEqual(self.tag_create_calls(), [["gh", "api",
                                                    "repos/" + self.br.REPO_SLUG + "/git/refs",
                                                    "-f", "ref=refs/tags/v1.0.1-build-1",
                                                    "-f", "sha=" + self.AFTER]])
        # Release: title "vX.Y.Z - Build N", marked as a GitHub pre-release.
        self.assertIn("v1.0.1-build-1", self.gh.releases)
        release = self.gh.releases["v1.0.1-build-1"]
        self.assertEqual(release["title"], "v1.0.1 - Build 1")
        self.assertTrue(release["prerelease"])
        self.assertIn("v1.0.1 - Build 1", out)

    def test_no_increment_creates_nothing(self):
        # Same PROG_BUILD at both commits: a normal commit.
        self.gh.set_file(self.BEFORE, PARSER_C, self.parser_source("1.0.1", 3))
        self.gh.set_file(self.AFTER, PARSER_C, self.parser_source("1.0.1", 3))
        code, out, _ = self.run_build()
        self.assertEqual(code, 0)
        self.assertIn("not incremented", out)
        self.assertEqual(self.gh.tags, {})
        self.assertEqual(self.gh.releases, {})

    def test_decrement_creates_nothing(self):
        self.gh.set_file(self.AFTER, PARSER_C, self.parser_source("1.0.1", 0))
        code, out, _ = self.run_build()
        self.assertEqual(code, 0)
        self.assertIn("not incremented", out)
        self.assertEqual(self.gh.tags, {})

    def test_version_change_creates_nothing(self):
        # A PROG_VERSION change belongs to the official publication flow.
        self.gh.set_file(self.BEFORE, PARSER_C, self.parser_source("1.0.0", 3))
        code, out, _ = self.run_build()
        self.assertEqual(code, 0)
        self.assertIn("PROG_VERSION changed", out)
        self.assertEqual(self.gh.tags, {})
        self.assertEqual(self.gh.releases, {})

    def test_new_branch_with_zero_before_creates_nothing(self):
        code, out, _ = self.run_build(before="0" * 40)
        self.assertEqual(code, 0)
        self.assertIn("No comparable commit pair", out)
        self.assertEqual(self.gh.tags, {})

    def test_missing_source_at_before_aborts(self):
        self.gh.remove_file(self.BEFORE, PARSER_C)
        code, _, err = self.run_build()
        self.assertNotEqual(code, 0)
        self.assertIn("cannot read", err)
        self.assertEqual(self.gh.tags, {})


# ===========================================================================
# 3. Safeguards: .development marker and version metadata
# ===========================================================================

class TestSafeguards(BuildReleaseTestBase):
    def test_missing_marker_aborts_without_tag_or_release(self):
        # Arduino Library Registry protection: a development build tag must
        # point at a commit containing the .development file.
        self.gh.remove_file(self.AFTER, ".development")
        code, _, err = self.run_build()
        self.assertNotEqual(code, 0)
        self.assertIn(".development", err)
        self.assertEqual(self.gh.tags, {})
        self.assertEqual(self.gh.releases, {})

    def test_version_metadata_drift_aborts(self):
        # A PROG_BUILD increment must never carry changed version metadata.
        self.gh.set_file(self.AFTER, "library.properties",
                         "name=parserDSMR\nversion=1.0.2\n")
        code, _, err = self.run_build()
        self.assertNotEqual(code, 0)
        self.assertIn("library.properties", err)
        self.assertEqual(self.gh.tags, {})
        self.assertEqual(self.gh.releases, {})

    def test_example_manifest_drift_aborts(self):
        self.gh.set_file(self.AFTER, EXAMPLE_MANIFEST,
                         'dependencies:\n  mrwheel/parserDSMR: "^9.9.9"\n')
        code, _, err = self.run_build()
        self.assertNotEqual(code, 0)
        self.assertIn(EXAMPLE_MANIFEST, err)
        self.assertEqual(self.gh.tags, {})

    def test_manifest_mismatch_on_library_json_aborts(self):
        self.gh.set_file(self.AFTER, "library.json",
                         json.dumps({"name": "parserDSMR", "version": "2.0.0"}))
        code, _, err = self.run_build()
        self.assertNotEqual(code, 0)
        self.assertIn("library.json", err)
        self.assertEqual(self.gh.tags, {})


# ===========================================================================
# 4. Duplicate prevention: idempotent and safe to rerun
# ===========================================================================

class TestDuplicatePrevention(BuildReleaseTestBase):
    def test_existing_tag_is_never_overwritten_or_moved(self):
        self.gh.add_tag("v1.0.1-build-1", "some-other-commit")
        code, out, _ = self.run_build()
        self.assertEqual(code, 0)
        # The existing tag still points at its original commit.
        self.assertEqual(self.gh.tags["v1.0.1-build-1"], "some-other-commit")
        # No tag was created through the API.
        self.assertEqual(self.tag_create_calls(), [])
        # The missing release was still created for the existing tag.
        self.assertIn("v1.0.1-build-1", self.gh.releases)

    def test_existing_release_is_skipped(self):
        # A rerun after a partially completed creation: tag and release exist.
        self.gh.add_tag("v1.0.1-build-1", self.AFTER)
        self.gh.add_release("v1.0.1-build-1")
        code, out, _ = self.run_build()
        self.assertEqual(code, 0)
        self.assertIn("already exists", out)
        self.assertEqual(len(self.gh.releases), 1)
        self.assertFalse(any(c[:3] == ["gh", "release", "create"] for c in self.gh.calls))

    def test_rerun_after_full_creation_creates_nothing_new(self):
        # First run creates everything; the second run changes nothing.
        code1, _, _ = self.run_build()
        self.assertEqual(code1, 0)
        tags_after_first = dict(self.gh.tags)
        releases_after_first = dict(self.gh.releases)
        code2, _, _ = self.run_build()
        self.assertEqual(code2, 0)
        self.assertEqual(self.gh.tags, tags_after_first)
        self.assertEqual(self.gh.releases, releases_after_first)


# ===========================================================================
# 5. Cleanup of previous development builds
# ===========================================================================

class TestCleanup(BuildReleaseTestBase):
    def test_cleanup_deletes_only_older_build_releases_and_tags(self):
        # Build releases of the previous version: deleted (release + tag).
        self.gh.add_release("v1.0.0-build-1")
        self.gh.add_tag("v1.0.0-build-1", "aaa")
        self.gh.add_release("v1.0.0-build-12")
        self.gh.add_tag("v1.0.0-build-12", "bbb")
        # Build releases of the new current version: kept.
        self.gh.add_release("v1.1.0-build-1")
        self.gh.add_tag("v1.1.0-build-1", "ccc")
        # Official releases and tags of every version: never touched.
        self.gh.add_release("v1.0.0")
        self.gh.add_tag("v1.0.0", "ddd")
        self.gh.add_release("v1.1.0")
        self.gh.add_tag("v1.1.0", "eee")

        code, out, _ = self.run_cleanup("1.1.0")
        self.assertEqual(code, 0)
        self.assertEqual(set(self.gh.releases), {"v1.1.0-build-1", "v1.0.0", "v1.1.0"})
        self.assertEqual(set(self.gh.tags), {"v1.1.0-build-1", "v1.0.0", "v1.1.0"})
        self.assertIn("Deleted 2", out)

    def test_cleanup_never_deletes_official_releases_or_tags(self):
        self.gh.add_release("v0.9.0")
        self.gh.add_tag("v0.9.0", "aaa")
        self.gh.add_release("v0.9.0-build-2")
        self.gh.add_tag("v0.9.0-build-2", "bbb")
        code, out, _ = self.run_cleanup("1.0.0")
        self.assertEqual(code, 0)
        self.assertIn("v0.9.0", self.gh.releases)
        self.assertIn("v0.9.0", self.gh.tags)
        self.assertNotIn("v0.9.0-build-2", self.gh.releases)
        self.assertNotIn("v0.9.0-build-2", self.gh.tags)

    def test_cleanup_deletes_orphan_build_tag_without_release(self):
        self.gh.add_tag("v1.0.0-build-5", "aaa")
        code, out, _ = self.run_cleanup("1.0.1")
        self.assertEqual(code, 0)
        self.assertNotIn("v1.0.0-build-5", self.gh.tags)

    def test_cleanup_with_nothing_stale_is_a_noop(self):
        self.gh.add_release("v1.1.0")
        self.gh.add_tag("v1.1.0", "aaa")
        code, out, _ = self.run_cleanup("1.1.0")
        self.assertEqual(code, 0)
        self.assertIn("Deleted 0", out)

    def test_cleanup_invalid_version_aborts(self):
        code, _, err = self.run_cleanup("not-a-version")
        self.assertNotEqual(code, 0)
        self.assertIn("not a valid", err)

    def test_cleanup_failure_is_reported_and_not_hidden(self):
        self.gh.add_release("v1.0.0-build-1")
        self.gh.add_tag("v1.0.0-build-1", "aaa")
        self.gh.fail_deletes.add("v1.0.0-build-1")
        code, _, err = self.run_cleanup("1.1.0")
        self.assertNotEqual(code, 0)
        self.assertIn("cleanup failed", err)
        # The failed deletion left its tag in place; a rerun can retry.
        self.assertIn("v1.0.0-build-1", self.gh.tags)


if __name__ == "__main__":
    unittest.main(verbosity=2)