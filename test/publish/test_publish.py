#!/usr/bin/env python3
# parserDSMR - automated tests for scripts/publish.py
# Date: 2026-12-21 · Build: 4
#
# These tests exercise the publishing orchestrator against an isolated fixture
# repository with every external effect stubbed: no real git command is run, no
# network access happens, no package is published and no release tag is ever
# created in the production repository. Run with:
#
#     python3 -m unittest discover -s test/publish -v
#
# or:
#
#     python3 test/publish/test_publish.py
#
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PUBLISH_PY = REPO_ROOT / "scripts" / "publish.py"


def load_publish():
    """Load scripts/publish.py as a module named 'publish' (main() does not run)."""
    spec = importlib.util.spec_from_file_location("publish", PUBLISH_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PublishTestBase(unittest.TestCase):
    """Base case: fixture repository + fully stubbed external effects."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="parserdsr-publish-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

        self.publish = load_publish()

        # --- configurable stub state -------------------------------------
        self.git_state = {
            "branch": "main",
            "head": "abc1234def567890",
            "clean": True,
            "local_tags": [],
            "remote_tags": [],
            "local_main": "abc1234def567890",
            "remote_main": "abc1234def567890",
            "local_tag_commits": {},    # tag -> commit for local tags
            "remote_tag_commits": {},   # tag -> commit for remote tags
            "annotated_tags": set(),    # tags that are annotated (peeled ref)
            "tag_tree": {},             # "commit:path" -> file content
            "tag_marker": False,        # .development present in the tagged tree
        }
        self.git_calls = []
        self.run_calls = []
        self.confirm_calls = []
        self.canned = {}          # substring -> (rc, output)
        self.diff_rc = 0
        self.esp_versions = []    # versions reported by the ESP registry
        self.esp_ok = True
        self.pio_latest = None    # latest PlatformIO version (None = not found)
        self.pio_ok = True
        # Arduino Library Manager detection runs through the REAL function
        # against these stubs: the local arduino-cli index and the
        # authoritative HTTP index cross-check.
        self.arduino_cli_rc = 0
        self.arduino_cli_output = "No libraries matching parserDSMR\n"
        self.arduino_index_ok = True
        self.arduino_index_libraries = []
        self.http_calls = []
        self.http_responses = {}
        self.secrets = ("PASS", "configured")
        self.env_protected = ("PASS", "automatic")
        self.ci = ("PASS", "ok")
        self.workflow = ("PASS", "present")
        self.tools_missing = set()
        self.confirm = True       # result of the publication confirmation
        self.resume_confirm = True
        # Recovery-specific stub state.
        self.gh_runs_by_commit = {}   # commit -> list of release run dicts
        self.gh_run_lookups = []      # commits queried for release runs
        self.release_exists_result = (True,
                                      "https://github.com/mrWheel/parserDSMR/releases/tag/vX")
        self.compat_result = ("FAIL",
                              "the historical workflow lacks: ESP-IDF environment "
                              "initialization before compote; rerunning the original "
                              "run is not sufficient")
        self.recovery_workflow = ("PASS", "recover-release.yml present on main")
        self.dispatch_result = (True, "987654")
        self.dispatch_calls = []

        self.fix = self._create_fixture(self.tmp)
        self._apply_patches()

    # -- fixture ----------------------------------------------------------
    def _create_fixture(self, tmp):
        fix = tmp
        (fix / "components/parserDSMR/src").mkdir(parents=True)
        (fix / "components/parserDSMR/include").mkdir(parents=True)
        (fix / "components/parserDSMR/adapter").mkdir(parents=True)
        (fix / "components/parserDSMR/examples/live_uart/main").mkdir(parents=True)
        (fix / "src").mkdir()
        (fix / "scripts").mkdir()
        (fix / "dist" / "platformio").mkdir(parents=True)
        (fix / "examples/BasicParser").mkdir(parents=True)
        (fix / "examples/P1Reader").mkdir(parents=True)
        (fix / "examples/AdvancedParser").mkdir(parents=True)

        (fix / "components/parserDSMR/src/dsmr_parser.c").write_text(
            "//-- Date: 2026-12-20 · Build: 1\n"
            'static const char *PROG_VERSION = "v1.0.1";\n'
            "static const uint32_t PROG_BUILD = 0;\n", encoding="utf-8")
        (fix / "components/parserDSMR/src/dsmr_decode.c").write_text("// decode\n", encoding="utf-8")
        (fix / "components/parserDSMR/include/dsmr_parser.h").write_text("// header\n", encoding="utf-8")
        (fix / "components/parserDSMR/adapter/dsmr_uart_esp32.c").write_text("// adapter\n", encoding="utf-8")
        (fix / "components/parserDSMR/idf_component.yml").write_text(
            '## Date: 2026-12-20 · Build: 1\nversion: "1.0.1"\n', encoding="utf-8")
        (fix / "components/parserDSMR/examples/live_uart/main/idf_component.yml").write_text(
            '## Date: 2026-12-20 · Build: 1\ndependencies:\n  mrwheel/parserDSMR: "^1.0.1"\n', encoding="utf-8")

        (fix / "library.properties").write_text("name=parserDSMR\nversion=1.0.1\n", encoding="utf-8")
        (fix / "library.json").write_text(
            json.dumps({"name": "parserDSMR", "version": "1.0.1"}, indent=2), encoding="utf-8")

        (fix / "README.md").write_text(
            "fileVersion: [1] 20-12-2026 - 00:00\n"
            'install with `idf.py add-dependency "mrwheel/parserDSMR^1.0.1"`\n', encoding="utf-8")
        (fix / "components/parserDSMR/README.md").write_text(
            "fileVersion: [1] 20-12-2026 - 00:00\n"
            'idf.py add-dependency "mrwheel/parserDSMR^1.0.1"\n'
            'lib_deps = mrwheel/parserDSMR@^1.0.1\n', encoding="utf-8")
        (fix / "publish.md").write_text("fileVersion: [1] 20-12-2026 - 00:00\n", encoding="utf-8")
        (fix / "testResults.md").write_text("# test results\n\n## 1. How testing works\n", encoding="utf-8")
        (fix / "LICENSE").write_text("GPL-3.0-or-later\n", encoding="utf-8")

        (fix / "src/dsmr_parser.c").write_text("// generated\n", encoding="utf-8")
        (fix / "src/dsmr_parser.h").write_text("// generated header\n", encoding="utf-8")
        (fix / "scripts/generate-src.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (fix / "examples/BasicParser/BasicParser.ino").write_text("// sketch\n", encoding="utf-8")
        (fix / "examples/P1Reader/P1Reader.ino").write_text("// sketch\n", encoding="utf-8")
        (fix / "examples/AdvancedParser/AdvancedParser.ino").write_text("// sketch\n", encoding="utf-8")

        return fix

    # -- patching ---------------------------------------------------------
    def _apply_patches(self):
        fix = self.fix
        p = self.publish

        replacements = {
            "REPO": fix,
            "PARSER_C": fix / "components/parserDSMR/src/dsmr_parser.c",
            "PARSER_H": fix / "components/parserDSMR/include/dsmr_parser.h",
            "COMPONENT_DIR": fix / "components/parserDSMR",
            "COMPONENT_MANIFEST": fix / "components/parserDSMR/idf_component.yml",
            "LIBRARY_PROPERTIES": fix / "library.properties",
            "LIBRARY_JSON": fix / "library.json",
            "TEST_RESULTS": fix / "testResults.md",
            "DEVELOPMENT_MARKER": fix / ".development",
            "GENERATE_SRC": fix / "scripts/generate-src.sh",
            "PACKAGE_PIO": fix / "scripts/package-platformio.sh",
            "RUN_PIO_TESTS": fix / "scripts/run-pio-tests.sh",
            "DIST_DIR": fix / "dist",
            "EXAMPLE_MANIFESTS": sorted((fix / "components/parserDSMR/examples").glob("*/main/idf_component.yml")),
            "DOC_FILES": [fix / "README.md", fix / "components/parserDSMR/README.md", fix / "publish.md"],
        }
        patcher = mock.patch.multiple(p, **replacements)
        patcher.start()
        self.addCleanup(patcher.stop)

        for name, func in [
            ("git", self._fake_git),
            ("run_command", self._fake_run_command),
            ("tool_path", self._fake_tool_path),
            ("http_get_json", self._fake_http),
            ("esp_published_versions", self._fake_esp),
            ("pio_latest_version", self._fake_pio),
            ("gh_secrets_configured", lambda: self.secrets),
            ("gh_environment_protected", lambda: self.env_protected),
            ("gh_ci_status_for_commit", lambda sha: self.ci),
            ("gh_release_workflow_exists", lambda: self.workflow),
            ("gh_latest_main_ci", lambda: ("PASS", "completed:success stub")),
            ("gh_available", lambda: True),
            ("gh_release_runs_for_commit", self._fake_gh_release_runs),
            ("gh_release_exists", lambda tag: self.release_exists_result),
            ("gh_historical_workflow_compatibility", lambda sha: self.compat_result),
            ("gh_recovery_workflow_available", lambda: self.recovery_workflow),
            ("gh_dispatch_recovery", self._fake_dispatch),
            ("confirm_publication", self._fake_confirm_publish),
            ("confirm_resume", self._fake_confirm_resume),
            ("check_distribution_packages", lambda version: p.Check("Distribution packages", "PASS", "stubbed")),
        ]:
            patch = mock.patch.object(p, name, func)
            patch.start()
            self.addCleanup(patch.stop)

        # Keep os.chdir(REPO) in main() from leaking between tests.
        self.addCleanup(os.chdir, str(REPO_ROOT))

    # -- stub implementations --------------------------------------------
    def _fake_git(self, *args, cwd=None):
        args = list(args)
        self.git_calls.append(args)
        st = self.git_state
        if args[:2] == ["branch", "--show-current"]:
            return 0, st["branch"]
        if args[:1] == ["rev-parse"] and args[1:] == ["HEAD"]:
            return 0, st["head"]
        if args[:1] == ["rev-parse"] and args[1:] == ["main"]:
            return 0, st["local_main"]
        if args[:2] == ["status", "--porcelain"]:
            return 0, ("" if st["clean"] else " M somefile")
        if args[:2] == ["tag", "--list"]:
            pat = args[2] if len(args) > 2 else ""
            if pat.endswith("*"):
                pref = pat[:-1]
                return 0, " ".join(t for t in st["local_tags"] if t.startswith(pref))
            return 0, (pat if pat in st["local_tags"] else "")
        if args[:1] == ["rev-list"]:
            # rev-list -n 1 <tag>: resolve a local tag to its commit.
            tag = args[-1]
            commit = st["local_tag_commits"].get(tag)
            if commit:
                return 0, commit
            return 128, "fatal: ambiguous argument '%s'" % tag
        if args[:2] == ["ls-remote", "--tags"]:
            lines = []
            for tag_name in st["remote_tags"]:
                commit = st["remote_tag_commits"].get(tag_name, "0" * 40)
                lines.append("%s\trefs/tags/%s" % (commit, tag_name))
                if tag_name in st["annotated_tags"]:
                    lines.append("%s\trefs/tags/%s^{}" % (commit, tag_name))
            return 0, "\n".join(lines)
        if args[:2] == ["ls-remote", "origin"]:
            return 0, st["remote_main"] + "\trefs/heads/main"
        if args[:1] == ["show"]:
            # git show <commit>:<path> — the tagged tree contents.
            spec = args[1] if len(args) > 1 else ""
            content = st["tag_tree"].get(spec)
            if content is None:
                return 128, "fatal: path '%s' does not exist" % spec
            return 0, content
        if args[:1] == ["cat-file"]:
            # cat-file -e <commit>:.development — marker presence in the tree.
            if args[-1].endswith(":.development") and st["tag_marker"]:
                return 0, ""
            return 128, "fatal: not a valid object name"
        return 0, ""

    def _fake_run_command(self, command, cwd=None, env=None):
        cmd = list(command)
        self.run_calls.append(cmd)
        joined = " ".join(cmd)
        if "generate-src.sh" in joined:
            return 0, "regenerated src/"
        if cmd and cmd[0] == "diff":
            return self.diff_rc, ("" if self.diff_rc == 0 else "Files differ")
        if cmd and cmd[0] == "arduino-cli":
            # The real arduino_indexed_versions() runs against this stub.
            return self.arduino_cli_rc, self.arduino_cli_output
        for substr, resp in self.canned.items():
            if substr in joined:
                return resp
        return 0, ""

    def _fake_http(self, url, timeout=20):
        self.http_calls.append(url)
        if self.publish.ARDUINO_INDEX_URL in url:
            # The authoritative Arduino index cross-check, driven by the
            # arduino_index_ok / arduino_index_libraries knobs.
            if not self.arduino_index_ok:
                return False, "network failure"
            return True, {"libraries": self.arduino_index_libraries}
        for substr, resp in self.http_responses.items():
            if substr in url:
                return resp
        return False, "no canned response for %s" % url

    def _fake_confirm_publish(self, version):
        self.confirm_calls.append(("publish", version))
        return self.confirm

    def _fake_confirm_resume(self, target):
        self.confirm_calls.append(("resume", target))
        return self.resume_confirm

    def _fake_tool_path(self, name):
        if name in self.tools_missing:
            return None
        return "/usr/bin/" + name

    def _fake_esp(self):
        if not self.esp_ok:
            return "UNAVAILABLE", [], "network failure"
        return "PASS", list(self.esp_versions), ""

    def _fake_pio(self):
        if not self.pio_ok:
            return "UNAVAILABLE", None, "network failure"
        return "PASS", self.pio_latest, ""

    def _fake_gh_release_runs(self, sha):
        self.gh_run_lookups.append(sha)
        return list(self.gh_runs_by_commit.get(sha, []))

    def _fake_dispatch(self, version):
        self.dispatch_calls.append(version)
        return self.dispatch_result

    # -- helpers ----------------------------------------------------------
    def _make_publish_ready(self, version="1.0.1"):
        """Configure stubs so every publication prerequisite passes."""
        self.git_state.update(branch="main", clean=True,
                              local_main="abc1234", remote_main="abc1234",
                              local_tags=[], remote_tags=[])
        self.esp_versions = ["1.0.0"]      # target version absent everywhere
        self.pio_latest = "1.0.0"
        self.arduino_cli_output = "No libraries matching parserDSMR\n"
        self.arduino_index_libraries = []
        self.diff_rc = 0
        self.secrets = ("PASS", "configured")
        self.env_protected = ("PASS", "automatic")
        self.ci = ("PASS", "ok")
        self.workflow = ("PASS", "present")

    def _read(self, path):
        return Path(path).read_text(encoding="utf-8")

    def _run_cmd(self, func, *args, **kwargs):
        """Run a command function, capturing output; return (exit, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        code = 0
        try:
            with redirect_stdout(out), redirect_stderr(err):
                func(*args, **kwargs)
        except SystemExit as exc:
            code = exc.code if exc.code is not None else 0
        return code, out.getvalue(), err.getvalue()

    def _snapshot(self):
        """Byte snapshot of the fixture repository (read-only check helper)."""
        snap = {}
        for path in sorted(self.fix.rglob("*")):
            if path.is_file():
                snap[str(path.relative_to(self.fix))] = path.read_bytes()
        return snap


# ===========================================================================
# 1-2. Help and no-parameter behaviour
# ===========================================================================

class TestHelp(PublishTestBase):
    def test_no_parameters_shows_help_and_has_no_side_effects(self):
        before = self._snapshot()
        out = io.StringIO()
        with redirect_stdout(out):
            code = self.publish.main([])
        text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("COMMANDS", text)
        self.assertIn("--publish", text)
        self.assertIn("RECOMMENDED ORDER", text)
        # The help documents the recovery commands and their side effects.
        self.assertIn("--resume X.Y.Z --dry-run", text)
        self.assertIn("RECOVERY", text)
        # No file was modified.
        self.assertEqual(before, self._snapshot())

    def test_help_flag_matches_no_parameter_help(self):
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                self.publish.main(["--help"])
        except SystemExit as exc:
            self.assertEqual(exc.code, 0)
        self.assertIn("parserDSMR publishing workflow", out.getvalue())

    def test_exactly_one_command_enforced(self):
        with self.assertRaises(SystemExit):
            self.publish.main(["--status", "--check"])

    def test_dry_run_alone_is_rejected(self):
        with self.assertRaises(SystemExit):
            self.publish.main(["--dry-run"])


# ===========================================================================
# 3. Semantic version validation
# ===========================================================================

class TestSemver(PublishTestBase):
    def test_valid_versions(self):
        for v in ["1.0.2", "0.0.0", "10.20.30"]:
            self.assertTrue(self.publish.is_valid_semver(v), v)

    def test_invalid_versions(self):
        for v in ["1.0", "1", "v1.0.2", "1.0.2-rc1", "01.0.0", "1.0.2.3", "", "abc"]:
            self.assertFalse(self.publish.is_valid_semver(v), v)

    def test_valid_tag(self):
        self.assertTrue(self.publish.is_valid_tag("v1.0.2"))
        for t in ["V1.0.2", "1.0.2", "v1.0", "v1.0.2-rc1"]:
            self.assertFalse(self.publish.is_valid_tag(t), t)

    def test_version_command_rejects_invalid(self):
        code, _, err = self._run_cmd(self.publish.cmd_version, "not-a-version")
        self.assertNotEqual(code, 0)
        self.assertIn("not a valid", err)


# ===========================================================================
# 4-6. Version synchronization and consistency
# ===========================================================================

class TestVersionSync(PublishTestBase):
    def test_sync_to_explicit_version_updates_all_fields(self):
        changed = []
        self.publish.sync_version_fields("1.0.2", changed)
        self.assertEqual(self.publish.read_prog_version(), "1.0.2")
        self.assertIn('version: "1.0.2"', self._read(self.publish.COMPONENT_MANIFEST))
        self.assertIn("version=1.0.2", self._read(self.publish.LIBRARY_PROPERTIES))
        self.assertIn('"version": "1.0.2"', self._read(self.publish.LIBRARY_JSON))
        self.assertIn('"^1.0.2"', self._read(self.publish.EXAMPLE_MANIFESTS[0]))
        self.assertIn("parserDSMR^1.0.2", self._read(self.fix / "README.md"))
        self.assertEqual(self.publish.verify_version_sync("1.0.2"), [])
        self.assertTrue(changed)

    def test_sync_updates_both_esp_idf_and_platformio_references(self):
        # The component README carries both the ESP-IDF (^) and the
        # PlatformIO (@^) reference formats; both must be synchronized and
        # the "@" must be preserved.
        self.publish.sync_version_fields("1.0.2", [])
        component_readme = self._read(self.fix / "components/parserDSMR/README.md")
        self.assertIn("parserDSMR^1.0.2", component_readme)
        self.assertIn("parserDSMR@^1.0.2", component_readme)
        self.assertNotIn("parserDSMR^1.0.1", component_readme)
        self.assertNotIn("parserDSMR@^1.0.1", component_readme)

    def test_sync_repairs_when_prog_version_already_changed(self):
        # The repair case: PROG_VERSION was manually bumped to 1.0.2 but the
        # other fields still say 1.0.1. --sync must fix the others, not reject.
        parser_c = self.fix / "components/parserDSMR/src/dsmr_parser.c"
        parser_c.write_text(parser_c.read_text().replace('"v1.0.1"', '"v1.0.2"'), encoding="utf-8")
        self.assertEqual(self.publish.read_prog_version(), "1.0.2")
        # Fields are now inconsistent.
        self.assertTrue(self.publish.version_consistency_problems())
        # --sync reads PROG_VERSION and synchronizes the rest.
        self.publish.cmd_sync()
        self.assertEqual(self.publish.verify_version_sync("1.0.2"), [])
        self.assertIn("version=1.0.2", self._read(self.publish.LIBRARY_PROPERTIES))

    def test_version_command_repairs_inconsistency_at_same_version(self):
        # PROG_VERSION already 1.0.1 but library.properties disagrees.
        (self.fix / "library.properties").write_text("name=parserDSMR\nversion=0.9.0\n", encoding="utf-8")
        self.assertTrue(self.publish.version_consistency_problems())
        self.publish.cmd_version("1.0.1")   # same version, repairs the rest
        self.assertEqual(self.publish.verify_version_sync("1.0.1"), [])

    def test_downgrade_is_rejected(self):
        code, _, err = self._run_cmd(self.publish.cmd_version, "1.0.0")
        self.assertNotEqual(code, 0)
        self.assertIn("downgrade", err)

    def test_version_consistency_problems_lists_offending_fields(self):
        (self.fix / "library.json").write_text(json.dumps({"name": "parserDSMR", "version": "9.9.9"}), encoding="utf-8")
        problems = self.publish.version_consistency_problems()
        self.assertTrue(any("library.json" in p for p in problems))

    def test_consistent_repo_has_no_problems(self):
        self.assertEqual(self.publish.version_consistency_problems(), [])

    def test_version_change_resets_prog_build_and_removes_marker(self):
        # Version preparation resets the development build counter and removes
        # the .development marker so the official tag never points at a
        # commit containing it.
        parser_c = self.fix / "components/parserDSMR/src/dsmr_parser.c"
        parser_c.write_text(parser_c.read_text().replace("PROG_BUILD = 0", "PROG_BUILD = 7"),
                            encoding="utf-8")
        self.publish.DEVELOPMENT_MARKER.write_text("")
        changed = []
        self.publish.sync_version_fields("1.0.2", changed)
        self.assertIn("PROG_BUILD = 0", parser_c.read_text(encoding="utf-8"))
        self.assertFalse(self.publish.DEVELOPMENT_MARKER.exists())
        self.assertTrue(any("PROG_BUILD: reset to 0" in c for c in changed))
        self.assertTrue(any(".development" in c for c in changed))

    def test_same_version_repair_keeps_marker_and_build_counter(self):
        # A same-version repair is not a version preparation: the marker and
        # the build counter must survive.
        parser_c = self.fix / "components/parserDSMR/src/dsmr_parser.c"
        parser_c.write_text(parser_c.read_text().replace("PROG_BUILD = 0", "PROG_BUILD = 7"),
                            encoding="utf-8")
        self.publish.DEVELOPMENT_MARKER.write_text("")
        self.publish.cmd_version("1.0.1")
        self.assertIn("PROG_BUILD = 7", parser_c.read_text(encoding="utf-8"))
        self.assertTrue(self.publish.DEVELOPMENT_MARKER.exists())

    def test_development_marker_present_blocks_publication(self):
        self._make_publish_ready()
        self.publish.DEVELOPMENT_MARKER.write_text("")
        checks = self.publish.publication_prerequisites("1.0.1")
        statuses = {c.name: c.status for c in checks}
        self.assertEqual(statuses["Development marker absent"], "FAIL")
        self.assertFalse(self.publish.prerequisites_pass(checks))


# ===========================================================================
# 7. Generated source consistency
# ===========================================================================

class TestGeneratedSources(PublishTestBase):
    def test_consistent_sources_pass(self):
        self.diff_rc = 0
        check = self.publish.check_generated_sources()
        self.assertEqual(check.status, "PASS")

    def test_outdated_sources_fail(self):
        self.diff_rc = 1
        check = self.publish.check_generated_sources()
        self.assertEqual(check.status, "FAIL")
        self.assertIn("out of date", check.detail)


# ===========================================================================
# 8-11. Git state detection in the publication prerequisites
# ===========================================================================

class TestGitStateDetection(PublishTestBase):
    def _prereq_statuses(self):
        checks = self.publish.publication_prerequisites("1.0.1")
        return {c.name: c.status for c in checks}

    def test_clean_tree_on_main_passes(self):
        self._make_publish_ready()
        statuses = self._prereq_statuses()
        self.assertEqual(statuses["On main branch"], "PASS")
        self.assertEqual(statuses["Working tree clean"], "PASS")
        self.assertEqual(statuses["Local matches remote main"], "PASS")

    def test_dirty_working_tree_detected(self):
        self._make_publish_ready()
        self.git_state["clean"] = False
        self.assertEqual(self._prereq_statuses()["Working tree clean"], "FAIL")

    def test_incorrect_branch_detected(self):
        self._make_publish_ready()
        self.git_state["branch"] = "feature-branch"
        self.assertEqual(self._prereq_statuses()["On main branch"], "FAIL")

    def test_local_remote_divergence_detected(self):
        self._make_publish_ready()
        self.git_state["remote_main"] = "ffffffffffffffff"
        self.assertEqual(self._prereq_statuses()["Local matches remote main"], "FAIL")

    def test_existing_local_tag_detected(self):
        self._make_publish_ready()
        self.git_state["local_tags"] = ["v1.0.1"]
        self.assertEqual(self._prereq_statuses()["Release tag not local"], "FAIL")

    def test_existing_remote_tag_detected(self):
        self._make_publish_ready()
        self.git_state["remote_tags"] = ["v1.0.1"]
        self.assertEqual(self._prereq_statuses()["Release tag not remote"], "FAIL")

    def test_version_command_refuses_existing_local_tag(self):
        self.git_state["local_tags"] = ["v1.0.2"]
        code, _, err = self._run_cmd(self.publish.cmd_version, "1.0.2")
        self.assertNotEqual(code, 0)
        self.assertIn("already exists", err)

    def test_prepare_refuses_existing_remote_tag(self):
        self.git_state["remote_tags"] = ["v1.0.2"]
        code, _, err = self._run_cmd(self.publish.cmd_prepare, "1.0.2")
        self.assertNotEqual(code, 0)
        self.assertIn("already exists", err)


# ===========================================================================
# 12. Failed test handling
# ===========================================================================

class TestFailedTests(PublishTestBase):
    def test_overall_fail_when_a_suite_fails(self):
        with mock.patch.multiple(self.publish,
                                 test_host=lambda: ("PASS", "ok"),
                                 test_esp_idf_builds=lambda: ("FAIL", "build broke"),
                                 test_arduino=lambda: ("PASS", "ok"),
                                 test_platformio=lambda: ("PASS", "ok")):
            suites, overall = self.publish.run_full_test_suite(write_report=False)
        self.assertEqual(overall, "FAIL")
        self.assertEqual(suites["ESP-IDF builds"][0], "FAIL")

    def test_overall_incomplete_when_tool_missing(self):
        with mock.patch.multiple(self.publish,
                                 test_host=lambda: ("PASS", "ok"),
                                 test_esp_idf_builds=lambda: ("UNAVAILABLE", "idf.py not on PATH"),
                                 test_arduino=lambda: ("PASS", "ok"),
                                 test_platformio=lambda: ("PASS", "ok")):
            suites, overall = self.publish.run_full_test_suite(write_report=False)
        self.assertEqual(overall, "INCOMPLETE")

    def test_overall_pass_when_all_pass(self):
        with mock.patch.multiple(self.publish,
                                 test_host=lambda: ("PASS", "2161 checks, 0 failures"),
                                 test_esp_idf_builds=lambda: ("PASS", "3/3"),
                                 test_arduino=lambda: ("PASS", "9/9; lint clean"),
                                 test_platformio=lambda: ("PASS", "matrix ok")):
            suites, overall = self.publish.run_full_test_suite(write_report=False)
        self.assertEqual(overall, "PASS")

    def test_test_command_exits_nonzero_on_failure(self):
        with mock.patch.multiple(self.publish,
                                 test_host=lambda: ("FAIL", "boom"),
                                 test_esp_idf_builds=lambda: ("PASS", "ok"),
                                 test_arduino=lambda: ("PASS", "ok"),
                                 test_platformio=lambda: ("PASS", "ok")):
            code, _, err = self._run_cmd(self.publish.cmd_test)
        self.assertNotEqual(code, 0)

    def test_test_command_writes_results_on_success(self):
        with mock.patch.multiple(self.publish,
                                 test_host=lambda: ("PASS", "2161 checks, 0 failures"),
                                 test_esp_idf_builds=lambda: ("PASS", "3/3"),
                                 test_arduino=lambda: ("PASS", "9/9"),
                                 test_platformio=lambda: ("PASS", "ok")):
            code, _, _ = self._run_cmd(self.publish.cmd_test)
        self.assertEqual(code, 0)
        results = self._read(self.publish.TEST_RESULTS)
        self.assertIn("RELEASE-RESULTS:BEGIN", results)
        self.assertIn("Overall: PASS", results)


# ===========================================================================
# Arduino lint mode selection (development vs official state)
# ===========================================================================

class TestArduinoLint(PublishTestBase):
    def _lint_calls(self):
        return [c for c in self.run_calls if c and c[0] == "arduino-lint"]

    def test_official_state_uses_library_manager_update_mode(self):
        # No .development marker: full Library Manager update lint.
        self.publish.test_arduino()
        self.assertEqual(self._lint_calls(),
                         [["arduino-lint", "--library-manager", "update",
                           "--compliance", "strict"]])

    def test_development_state_relaxes_library_manager_rules(self):
        # .development present: rule LS006 would fail strict lint on purpose,
        # so the LM acceptance rules are relaxed; every other rule stays
        # enforced. The official release commit never carries the marker.
        self.publish.DEVELOPMENT_MARKER.write_text("")
        self.publish.test_arduino()
        self.assertEqual(self._lint_calls(),
                         [["arduino-lint", "--library-manager", "false",
                           "--compliance", "specification"]])


# ===========================================================================
# 13. Missing credentials and prerequisites
# ===========================================================================

class TestPrerequisites(PublishTestBase):
    def test_missing_secrets_block_publication(self):
        self._make_publish_ready()
        self.secrets = ("FAIL", "missing secrets: PLATFORMIO_AUTH_TOKEN")
        checks = self.publish.publication_prerequisites("1.0.1")
        statuses = {c.name: c.status for c in checks}
        self.assertEqual(statuses["Publication credentials configured"], "FAIL")
        self.assertFalse(self.publish.prerequisites_pass(checks))

    def test_environment_without_manual_gate_allows_publication(self):
        self._make_publish_ready()
        self.env_protected = (
            "PASS",
            "production environment exists without manual approval gates")
        checks = self.publish.publication_prerequisites("1.0.1")
        statuses = {c.name: c.status for c in checks}
        self.assertEqual(statuses["Production environment automatic"], "PASS")
        self.assertTrue(self.publish.prerequisites_pass(checks))

    def test_manual_environment_gate_blocks_publication(self):
        self._make_publish_ready()
        self.env_protected = ("FAIL", "remove manual approval gates: required_reviewers")
        checks = self.publish.publication_prerequisites("1.0.1")
        statuses = {c.name: c.status for c in checks}
        self.assertEqual(statuses["Production environment automatic"], "FAIL")
        self.assertFalse(self.publish.prerequisites_pass(checks))

    def test_environment_without_protection_rules_is_valid(self):
        fresh = load_publish()
        with mock.patch.object(fresh, "gh_available", return_value=True), \
                mock.patch.object(fresh, "run_command",
                                  return_value=(0, "\n")):
            self.assertEqual(
                fresh.gh_environment_protected(),
                ("PASS", "production environment exists without manual approval gates"))

    def test_environment_required_reviewers_are_rejected(self):
        fresh = load_publish()
        with mock.patch.object(fresh, "gh_available", return_value=True), \
                mock.patch.object(fresh, "run_command",
                                  return_value=(0, "required_reviewers\n")):
            self.assertEqual(
                fresh.gh_environment_protected(),
                ("FAIL", "remove manual approval gates: required_reviewers"))

    def test_ci_failure_blocks_publication(self):
        self._make_publish_ready()
        self.ci = ("FAIL", "not successful: Host tests")
        checks = self.publish.publication_prerequisites("1.0.1")
        statuses = {c.name: c.status for c in checks}
        self.assertEqual(statuses["CI passed for exact commit"], "FAIL")

    def test_unavailable_registry_blocks_publication(self):
        self._make_publish_ready()
        self.esp_ok = False   # ESP registry unreachable -> UNKNOWN
        checks = self.publish.publication_prerequisites("1.0.1")
        statuses = {c.name: c.status for c in checks}
        self.assertEqual(statuses["Version not already published"], "UNAVAILABLE")
        self.assertFalse(self.publish.prerequisites_pass(checks))

    def test_all_prerequisites_pass_on_ready_repo(self):
        self._make_publish_ready()
        checks = self.publish.publication_prerequisites("1.0.1")
        self.assertTrue(self.publish.prerequisites_pass(checks),
                        [c.line() for c in checks if c.status != "PASS"])


# ===========================================================================
# 14-16. Publication confirmation, cancellation, dry run
# ===========================================================================

class TestPublication(PublishTestBase):
    def test_confirm_publication_exact_match(self):
        # Exercise the real confirmation logic on an unpatched module.
        real = load_publish()
        self.assertTrue(real.confirm_publication("1.0.2", input_func=lambda _: "PUBLISH 1.0.2"))

    def test_confirm_publication_rejects_bare_enter_and_wrong_text(self):
        real = load_publish()
        self.assertFalse(real.confirm_publication("1.0.2", input_func=lambda _: ""))
        self.assertFalse(real.confirm_publication("1.0.2", input_func=lambda _: "yes"))
        self.assertFalse(real.confirm_publication("1.0.2", input_func=lambda _: "publish 1.0.2"))
        self.assertFalse(real.confirm_publication("1.0.2", input_func=lambda _: "PUBLISH 1.0.3"))

    def test_publish_dry_run_creates_no_tag_and_no_confirmation(self):
        self._make_publish_ready()
        self.confirm = False   # must never be consulted in a dry run
        code, out, _ = self._run_cmd(self.publish.cmd_publish, dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn("Dry run", out)
        # The confirmation was never reached, and nothing was created or pushed.
        self.assertEqual(self.confirm_calls, [])
        self.assertNotIn(["tag", "v1.0.1"], self.git_calls)
        self.assertEqual([c for c in self.git_calls if c and c[0] == "push"], [])

    def test_publish_cancelled_creates_no_tag(self):
        self._make_publish_ready()
        self.confirm = False
        code, out, _ = self._run_cmd(self.publish.cmd_publish)
        self.assertEqual(code, 0)   # cancellation is not an error
        self.assertIn("cancelled", out.lower())
        self.assertEqual(len(self.confirm_calls), 1)   # confirmation WAS requested
        self.assertNotIn(["tag", "v1.0.1"], self.git_calls)
        self.assertEqual([c for c in self.git_calls if c and c[0] == "push"], [])

    def test_publish_confirmed_creates_tag_and_restores_marker(self):
        self._make_publish_ready()
        self.confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_publish)
        self.assertEqual(code, 0)
        self.assertIn(["tag", "v1.0.1"], self.git_calls)
        # The release tag is pushed first; then main carrying the restored
        # .development marker. Nothing else is pushed.
        pushes = [c for c in self.git_calls if c and c[0] == "push"]
        self.assertEqual(pushes, [["push", "origin", "v1.0.1"], ["push", "origin", "main"]])
        # The marker was restored for continued development and committed.
        self.assertTrue(self.publish.DEVELOPMENT_MARKER.exists())
        self.assertIn(["add", ".development"], self.git_calls)
        self.assertTrue(any(c[:2] == ["commit", "-m"] for c in self.git_calls))

    def test_publish_aborts_when_development_marker_present(self):
        # Arduino Library Registry protection: the official release tag must
        # never point at a commit containing .development. Version
        # preparation removes it; publishing must refuse while it is present.
        self._make_publish_ready()
        self.publish.DEVELOPMENT_MARKER.write_text("")
        self.confirm = True
        code, _, err = self._run_cmd(self.publish.cmd_publish)
        self.assertNotEqual(code, 0)
        # Aborted before any confirmation, tag or push.
        self.assertEqual(self.confirm_calls, [])
        self.assertNotIn(["tag", "v1.0.1"], self.git_calls)
        self.assertEqual([c for c in self.git_calls if c and c[0] == "push"], [])

    def test_publish_aborts_when_prerequisites_fail(self):
        self._make_publish_ready()
        self.git_state["branch"] = "not-main"
        self.confirm = True
        code, _, err = self._run_cmd(self.publish.cmd_publish)
        self.assertNotEqual(code, 0)
        # Aborted before any tag/push.
        self.assertNotIn(["tag", "v1.0.1"], self.git_calls)
        self.assertEqual([c for c in self.git_calls if c and c[0] == "push"], [])


# ===========================================================================
# 17. Partial publication detection
# ===========================================================================

class TestPartialPublication(PublishTestBase):
    def test_partial_state_detected(self):
        # ESP missing 1.0.1, PlatformIO has it: the real v1.0.1 situation.
        self.esp_versions = ["1.0.0"]
        self.pio_latest = "1.0.1"
        state = self.publish.channel_publication_state("1.0.1")
        self.assertEqual(state["espressif"], "NOT_PUBLISHED")
        self.assertEqual(state["platformio"], "PUBLISHED")
        self.assertEqual(state["arduino"], "NOT_PUBLISHED")

    def test_all_published_detected(self):
        self.esp_versions = ["1.0.1"]
        self.pio_latest = "1.0.1"
        self.arduino_cli_output = 'Name: "parserDSMR"\n  Versions: [1.0.1]\n'
        state = self.publish.channel_publication_state("1.0.1")
        self.assertEqual(set(state.values()), {"PUBLISHED"})

    def test_unavailable_registry_is_not_absence(self):
        self.esp_ok = False
        state = self.publish.channel_publication_state("1.0.1")
        self.assertEqual(state["espressif"], "UNKNOWN")

    def test_pio_version_older_than_latest_is_inconclusive(self):
        # The PlatformIO CLI only reports the latest version. When a newer
        # version is published, the state of an older one cannot be confirmed;
        # it must never be treated as confirmed absent.
        self.esp_versions = ["1.0.1"]
        self.pio_latest = "1.0.2"
        state = self.publish.channel_publication_state("1.0.1")
        self.assertEqual(state["platformio"], "UNKNOWN")

    def test_pio_version_higher_than_latest_is_confirmed_absent(self):
        self.esp_versions = ["1.0.1"]
        self.pio_latest = "1.0.0"
        state = self.publish.channel_publication_state("1.0.1")
        self.assertEqual(state["platformio"], "NOT_PUBLISHED")

    def test_published_version_blocks_prepare(self):
        self.esp_versions = ["1.0.1"]
        code, _, err = self._run_cmd(self.publish.cmd_prepare, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("already published", err)


# ===========================================================================
# 18. Safe publication recovery
# ===========================================================================

class TestRecovery(PublishTestBase):
    """Recovery of a partially published official release.

    The scenarios mirror the real v1.0.1 situation: the release tag points at
    an older commit than the current main HEAD, the original release workflow
    run failed, one registry is missing the version while another already has
    it, and the GitHub Release already exists.
    """

    TAG_COMMIT = "c29a3fef2d44ec6a2c6423b9dcb89734548966b7"
    HEAD_COMMIT = "ae4a1ffdadf5cef6aedefc5958493f826dde6dfd"

    def _stub_tag_tree(self, commit, version):
        """A tagged tree whose version fields all agree with `version`."""
        self.git_state["tag_tree"] = {
            "%s:components/parserDSMR/src/dsmr_parser.c" % commit:
                'static const char *PROG_VERSION = "v%s";\n'
                'static const uint32_t PROG_BUILD = 0;\n' % version,
            "%s:library.properties" % commit:
                "name=parserDSMR\nversion=%s\n" % version,
            "%s:library.json" % commit:
                json.dumps({"name": "parserDSMR", "version": version}),
            "%s:components/parserDSMR/idf_component.yml" % commit:
                'version: "%s"\n' % version,
        }
        self.git_state["tag_marker"] = False

    def _stub_release(self, version="1.0.1"):
        """The real v1.0.1 situation, fully stubbed.

        HEAD differs from the tag commit; the original run exists for the TAG
        commit; ESP misses the version, PlatformIO and Arduino have it, and
        the GitHub Release exists.
        """
        self.git_state["head"] = self.HEAD_COMMIT
        self.git_state["remote_tags"] = ["v%s" % version]
        self.git_state["remote_tag_commits"] = {"v%s" % version: self.TAG_COMMIT}
        self.git_state["local_tags"] = ["v%s" % version]
        self.git_state["local_tag_commits"] = {"v%s" % version: self.TAG_COMMIT}
        self._stub_tag_tree(self.TAG_COMMIT, version)
        self.esp_versions = ["1.0.0"]
        self.pio_latest = version
        self.arduino_cli_output = 'Name: "parserDSMR"\n  Versions: [%s]\n' % version
        self.gh_runs_by_commit[self.TAG_COMMIT] = [
            {"databaseId": 555, "event": "push", "status": "completed",
             "conclusion": "failure", "headSha": self.TAG_COMMIT,
             "createdAt": "2026-12-20T11:45:01Z"}]
        self.compat_result = ("FAIL", "the historical workflow lacks: ESP-IDF "
                              "environment initialization before compote; "
                              "rerunning the original run is not sufficient")
        self.release_exists_result = (
            True, "https://github.com/mrWheel/parserDSMR/releases/tag/v%s" % version)
        self.recovery_workflow = ("PASS", "recover-release.yml present on main")
        self.dispatch_result = (True, "987654")

    def _dispatch_calls(self):
        # gh_dispatch_recovery is stubbed at the function level; it records
        # the dispatched version here instead of going through run_command.
        return list(self.dispatch_calls)

    # -- tag resolution -----------------------------------------------------

    def test_resume_resolves_the_tag_commit_not_head(self):
        # The original bug: recovery searched for a workflow run matching the
        # current HEAD of main instead of the commit referenced by the tag.
        self._stub_release()
        # A decoy run exists for the HEAD commit; recovery must never use it.
        self.gh_runs_by_commit[self.HEAD_COMMIT] = [
            {"databaseId": 999, "event": "push", "status": "completed",
             "conclusion": "success", "headSha": self.HEAD_COMMIT,
             "createdAt": "2026-12-21T00:00:00Z"}]
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        # The run was looked up by the TAG commit, never by HEAD.
        self.assertEqual(self.gh_run_lookups, [self.TAG_COMMIT])
        # The original run of the tagged commit was reported, not the decoy.
        self.assertIn("#555", out)
        self.assertNotIn("#999", out)
        # The plan shows the tag commit, not HEAD.
        self.assertIn(self.TAG_COMMIT, out)

    def test_resume_blocks_on_local_remote_tag_mismatch(self):
        self._stub_release()
        self.git_state["local_tag_commits"]["v1.0.1"] = "1" * 40
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("BLOCKED", out)
        self.assertIn("disagree", out)
        self.assertEqual(self._dispatch_calls(), [])

    def test_resume_without_any_tag_reports_nothing_to_recover(self):
        self._stub_release()
        self.git_state["remote_tags"] = []
        self.git_state["local_tags"] = []
        self.git_state["remote_tag_commits"] = {}
        self.git_state["local_tag_commits"] = {}
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertIn("no release to recover", out)
        self.assertEqual(self._dispatch_calls(), [])

    def test_resume_local_tag_only_was_never_pushed(self):
        self._stub_release()
        self.git_state["remote_tags"] = []
        self.git_state["remote_tag_commits"] = {}
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("never pushed", out)
        self.assertEqual(self._dispatch_calls(), [])

    def test_resume_handles_annotated_tags(self):
        # An annotated tag ref points at a tag object; the peeled ^{} ref
        # points at the commit. Resolution must use the commit.
        self._stub_release()
        self.git_state["annotated_tags"] = {"v1.0.1"}
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertEqual(self.gh_run_lookups, [self.TAG_COMMIT])
        self.assertEqual(len(self._dispatch_calls()), 1)

    def test_resume_rejects_invalid_version(self):
        code, _, err = self._run_cmd(self.publish.cmd_resume, "1.0.1-build-1")
        self.assertNotEqual(code, 0)
        self.assertIn("not a valid", err)
        self.assertEqual(self._dispatch_calls(), [])

    # -- original workflow run -----------------------------------------------

    def test_resume_selects_the_most_recent_of_multiple_runs(self):
        self._stub_release()
        self.gh_runs_by_commit[self.TAG_COMMIT].append(
            {"databaseId": 777, "event": "push", "status": "completed",
             "conclusion": "failure", "headSha": self.TAG_COMMIT,
             "createdAt": "2026-12-20T12:00:00Z"})
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertIn("Found 2 release workflow runs", out)
        self.assertIn("#777", out)

    def test_resume_without_a_found_run_still_plans_recovery(self):
        # The original run is diagnostic context; the recovery workflow
        # re-validates everything from the tagged source itself.
        self._stub_release()
        self.gh_runs_by_commit = {}
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertIn("No release workflow run found", out)
        self.assertEqual(len(self._dispatch_calls()), 1)

    def test_resume_reports_historical_workflow_incompatibility(self):
        self._stub_release()
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertIn("Historical workflow:", out)
        self.assertIn("rerunning the original run is not sufficient", out)

    # -- the recovery plan ----------------------------------------------------

    def test_resume_plan_publishes_only_the_missing_version(self):
        self._stub_release()
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertIn("WOULD PUBLISH", out)                       # ESP missing
        self.assertIn("SKIP (already published)", out)             # PIO present
        self.assertIn("preserve the existing GitHub Release", out)
        self.assertIn("publish ESP Component Registry version 1.0.1", out)
        self.assertNotIn("publish PlatformIO Registry version", out)

    def test_resume_all_published_needs_no_recovery(self):
        self._stub_release()
        self.esp_versions = ["1.0.1"]
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertIn("No recovery is necessary", out)
        self.assertEqual(self.confirm_calls, [])
        self.assertEqual(self._dispatch_calls(), [])

    def test_resume_creates_missing_github_release(self):
        self._stub_release()
        self.release_exists_result = (False, None)
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertIn("WOULD CREATE", out)
        self.assertEqual(len(self._dispatch_calls()), 1)

    # -- blocking conditions ---------------------------------------------------

    def test_resume_blocked_on_unavailable_registry(self):
        self._stub_release()
        self.esp_ok = False
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("BLOCKED", out)
        self.assertIn("could not be queried", out)
        # A blocked recovery never confirms and never dispatches.
        self.assertEqual(self.confirm_calls, [])
        self.assertEqual(self._dispatch_calls(), [])

    def test_resume_blocked_on_development_marker_in_tagged_tree(self):
        self._stub_release()
        self.git_state["tag_marker"] = True
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("BLOCKED", out)
        self.assertIn(".development marker", out)
        self.assertEqual(self._dispatch_calls(), [])

    def test_resume_blocked_on_version_mismatch_in_tagged_tree(self):
        self._stub_release()
        self.git_state["tag_tree"]["%s:library.properties" % self.TAG_COMMIT] = \
            "name=parserDSMR\nversion=0.9.0\n"
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("BLOCKED", out)
        self.assertEqual(self._dispatch_calls(), [])

    def test_resume_blocked_when_release_status_unverifiable(self):
        self._stub_release()
        self.release_exists_result = (None, None)
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("BLOCKED", out)
        self.assertEqual(self._dispatch_calls(), [])

    # -- confirmation and dispatch ----------------------------------------------

    def test_resume_requires_exact_confirmation_and_dispatches(self):
        self._stub_release()
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertEqual(self.confirm_calls, [("resume", "1.0.1")])
        self.assertEqual(self.dispatch_calls, ["1.0.1"])
        # The workflow URL is displayed for the owner.
        self.assertIn("https://github.com/mrWheel/parserDSMR/actions/runs/987654", out)

    def test_dispatch_uses_the_recovery_workflow_command(self):
        # The real gh_dispatch_recovery() builds the dispatch command; verify
        # its exact form against a stubbed run_command.
        fresh = load_publish()
        calls = []

        def fake_run(command, cwd=None, env=None):
            calls.append(list(command))
            if command[:3] == ["gh", "workflow", "run"]:
                return 0, ""
            if command[:3] == ["gh", "run", "list"]:
                return 0, "987654\n"
            return 0, ""

        with mock.patch.object(fresh, "run_command", fake_run), \
                mock.patch.object(fresh, "gh_available", lambda: True), \
                mock.patch("time.sleep"):
            ok, result = fresh.gh_dispatch_recovery("1.0.1")
        self.assertTrue(ok)
        self.assertEqual(result, 987654)
        self.assertIn(
            ["gh", "workflow", "run", "recover-release.yml", "--ref", "main",
             "-f", "version=1.0.1"], calls)

    def test_resume_cancelled_does_not_dispatch(self):
        self._stub_release()
        self.resume_confirm = False
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertIn("cancelled", out.lower())
        self.assertEqual(self._dispatch_calls(), [])

    def test_resume_requires_the_recovery_workflow_on_main(self):
        self._stub_release()
        self.recovery_workflow = ("FAIL", "recover-release.yml not found on main")
        self.resume_confirm = True
        code, out, err = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("recovery workflow is not available", err)
        self.assertEqual(self._dispatch_calls(), [])

    def test_resume_reports_dispatch_failure(self):
        self._stub_release()
        self.dispatch_result = (False, "gh workflow run failed")
        self.resume_confirm = True
        code, out, err = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("could not dispatch", err)

    # -- dry run ------------------------------------------------------------------

    def test_resume_dry_run_is_read_only(self):
        self._stub_release()
        before = self._snapshot()
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1", dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn("dry run", out.lower())
        self.assertIn("WOULD PUBLISH", out)
        self.assertIn("SKIP (already published)", out)
        # Nothing was confirmed, dispatched or changed.
        self.assertEqual(self.confirm_calls, [])
        self.assertEqual(self._dispatch_calls(), [])
        self.assertEqual(before, self._snapshot())

    def test_resume_dry_run_shows_blocked_conditions(self):
        self._stub_release()
        self.esp_ok = False
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1", dry_run=True)
        self.assertEqual(code, 0)   # the inspection itself succeeded
        self.assertIn("BLOCKED", out)
        self.assertEqual(self._dispatch_calls(), [])

    def test_resume_dry_run_all_published(self):
        self._stub_release()
        self.esp_versions = ["1.0.1"]
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1", dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn("No recovery is necessary", out)
        self.assertEqual(self._dispatch_calls(), [])


class TestResumeConfirmation(PublishTestBase):
    """The real confirm_resume prompt (the harness stubs it for the other
    tests; here a freshly loaded module is used)."""

    def test_exact_confirmation_required(self):
        fresh = load_publish()
        out = io.StringIO()
        with redirect_stdout(out):
            with mock.patch("builtins.input", return_value="RESUME 1.0.1"):
                self.assertTrue(fresh.confirm_resume("1.0.1"))
        self.assertIn("RESUME 1.0.1", out.getvalue())
        self.assertIn("continues automatically", out.getvalue())
        self.assertNotIn("requires production environment approval",
                         out.getvalue())

    def test_wrong_or_empty_confirmation_rejected(self):
        fresh = load_publish()
        for answer in ["", "resume 1.0.1", "RESUME", "1.0.1", "RESUME 1.0.2",
                       "PUBLISH 1.0.1"]:
            with mock.patch("builtins.input", return_value=answer):
                self.assertFalse(fresh.confirm_resume("1.0.1"), answer)


# ===========================================================================
# 19. Arduino Library Manager index detection
# ===========================================================================

class TestArduinoDetection(PublishTestBase):
    """The real arduino_indexed_versions() against the stubbed arduino-cli
    index and the authoritative HTTP index."""

    def test_parses_the_cli_versions_line(self):
        self.arduino_cli_output = ('Name: "parserDSMR"\n'
                                   '  Author: Willem Aandewiel\n'
                                   '  Versions: [1.0.1]\n')
        status, versions, reason = self.publish.arduino_indexed_versions()
        self.assertEqual(status, "PASS")
        self.assertEqual(versions, ["1.0.1"])
        self.assertEqual(reason, "")

    def test_local_absence_cross_checked_with_authoritative_index(self):
        # The local cache is stale: the local index shows nothing, but the
        # authoritative index has the version. A stale local cache must never
        # be reported as a real absence.
        self.arduino_cli_output = "No libraries matching parserDSMR\n"
        self.arduino_index_libraries = [{"name": "parserDSMR", "version": "1.0.1"}]
        status, versions, reason = self.publish.arduino_indexed_versions()
        self.assertEqual(status, "PASS")
        self.assertEqual(versions, ["1.0.1"])
        self.assertIn("stale", reason)

    def test_confirmed_absent_when_both_sources_agree(self):
        self.arduino_cli_output = "No libraries matching parserDSMR\n"
        self.arduino_index_libraries = []
        status, versions, _ = self.publish.arduino_indexed_versions()
        self.assertEqual(status, "PASS")
        self.assertEqual(versions, [])

    def test_cli_missing_uses_the_authoritative_index(self):
        self.tools_missing.add("arduino-cli")
        self.arduino_index_libraries = [{"name": "parserDSMR", "version": "1.0.1"}]
        status, versions, _ = self.publish.arduino_indexed_versions()
        self.assertEqual(status, "PASS")
        self.assertEqual(versions, ["1.0.1"])

    def test_unavailable_when_no_source_can_be_queried(self):
        self.tools_missing.add("arduino-cli")
        self.arduino_index_ok = False
        status, versions, reason = self.publish.arduino_indexed_versions()
        self.assertEqual(status, "UNAVAILABLE")
        self.assertIsNone(versions)
        self.assertTrue(reason)

    def test_local_absence_unconfirmed_when_index_unreachable(self):
        # The local index shows nothing but the authoritative index cannot be
        # reached: never report a confirmed absence on a single source.
        self.arduino_cli_output = "No libraries matching parserDSMR\n"
        self.arduino_index_ok = False
        status, _, reason = self.publish.arduino_indexed_versions()
        self.assertEqual(status, "UNAVAILABLE")
        self.assertIn("unreachable", reason)

    def test_unexpected_cli_output_falls_back_to_index(self):
        self.arduino_cli_output = "some unexpected error output\n"
        self.arduino_index_ok = False
        status, _, _ = self.publish.arduino_indexed_versions()
        self.assertEqual(status, "UNAVAILABLE")

    def test_channel_state_uses_indexed_versions(self):
        self.arduino_cli_output = 'Name: "parserDSMR"\n  Versions: [1.0.1, 1.0.0]\n'
        state = self.publish.channel_publication_state("1.0.1")
        self.assertEqual(state["arduino"], "PUBLISHED")
        self.arduino_cli_output = 'Name: "parserDSMR"\n  Versions: [1.0.0]\n'
        state = self.publish.channel_publication_state("1.0.1")
        self.assertEqual(state["arduino"], "NOT_PUBLISHED")


# ===========================================================================
# 20. Status report
# ===========================================================================

class TestStatusReport(PublishTestBase):
    """The read-only --status report."""

    def _status(self):
        _, out, _ = self._run_cmd(self.publish.cmd_status)
        return out

    def test_status_reports_partial_publication_and_next_command(self):
        self._make_publish_ready()
        self.git_state["remote_tags"] = ["v1.0.1"]
        self.git_state["remote_tag_commits"] = {"v1.0.1": "c29a3fef"}
        self.esp_versions = ["1.0.0"]          # ESP missing 1.0.1
        self.pio_latest = "1.0.1"              # PIO has it
        out = self._status()
        self.assertIn("Partially published:      yes", out)
        self.assertIn("Recovery required:         yes", out)
        self.assertIn("python3 scripts/publish.py --resume 1.0.1 --dry-run", out)

    def test_status_reports_fully_published(self):
        self._make_publish_ready()
        self.git_state["remote_tags"] = ["v1.0.1"]
        self.git_state["remote_tag_commits"] = {"v1.0.1": "c29a3fef"}
        self.esp_versions = ["1.0.1"]
        self.pio_latest = "1.0.1"
        self.arduino_cli_output = 'Name: "parserDSMR"\n  Versions: [1.0.1]\n'
        self.release_exists_result = (True, "https://example.invalid/r")
        out = self._status()
        self.assertIn("Recovery required:         no", out)

    def test_status_reports_unpushed_tag(self):
        self._make_publish_ready()
        out = self._status()
        self.assertIn("nothing to recover", out)
        self.assertIn("--publish --dry-run", out)

    def test_status_reports_blocked_recovery(self):
        self._make_publish_ready()
        self.git_state["remote_tags"] = ["v1.0.1"]
        self.git_state["remote_tag_commits"] = {"v1.0.1": "c29a3fef"}
        self.esp_ok = False
        self.pio_latest = "1.0.0"
        out = self._status()
        self.assertIn("BLOCKED", out)

    def test_status_reports_marker_and_prog_build(self):
        self._make_publish_ready()
        self.publish.DEVELOPMENT_MARKER.write_text("")
        parser_c = self.fix / "components/parserDSMR/src/dsmr_parser.c"
        parser_c.write_text(
            parser_c.read_text().replace("PROG_BUILD = 0", "PROG_BUILD = 7"),
            encoding="utf-8")
        out = self._status()
        self.assertIn("present (development state)", out)
        self.assertIn("PROG_BUILD:            7", out)

    def test_status_is_read_only(self):
        self._make_publish_ready()
        before = self._snapshot()
        self._status()
        self.assertEqual(before, self._snapshot())


# ===========================================================================
# 21. Workflow definitions (static safety properties)
# ===========================================================================

class TestWorkflowDefinitions(PublishTestBase):
    """Static checks on the real .github/workflows files (read-only).

    These verify the structural properties the recovery design depends on.
    """

    WORKFLOWS = REPO_ROOT / ".github" / "workflows"

    def _read(self, name):
        return (self.WORKFLOWS / name).read_text(encoding="utf-8")

    def test_recovery_workflow_is_dispatch_only(self):
        text = self._read("recover-release.yml")
        self.assertIn("workflow_dispatch:", text)
        self.assertNotIn("pull_request", text)
        # No automatic trigger of any kind.
        self.assertNotIn("  push:", text)
        self.assertNotIn("schedule:", text)

    def test_recovery_workflow_validates_its_input(self):
        text = self._read("recover-release.yml")
        # Independent input validation (strict X.Y.Z).
        self.assertIn(
            "grep -Eq '^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$'", text)
        # Annotated tags are peeled to the commit.
        self.assertIn("git/tags/", text)
        # The historical source is packaged, never the current main.
        self.assertIn("source_ref", text)

    def test_recovery_workflow_shares_the_pipeline_and_never_cleans_up(self):
        text = self._read("recover-release.yml")
        self.assertIn("uses: ./.github/workflows/publish-pipeline.yml", text)
        self.assertIn("cleanup_builds: false", text)

    def test_publication_workflows_forward_secrets_to_pipeline(self):
        for name in ("release.yml", "recover-release.yml"):
            with self.subTest(workflow=name):
                text = self._read(name)
                self.assertIn(
                    "uses: ./.github/workflows/publish-pipeline.yml", text)
                self.assertIn("secrets: inherit", text)

    def test_release_and_recovery_share_one_concurrency_group(self):
        release = self._read("release.yml")
        recover = self._read("recover-release.yml")
        # release.yml: parserdsr-release-${{ github.ref }} (= refs/tags/vX.Y.Z)
        self.assertIn("group: parserdsr-release-${{ github.ref }}", release)
        # recover-release.yml builds the same group string for the same tag.
        self.assertIn(
            "group: parserdsr-release-refs/tags/v${{ github.event.inputs.version }}",
            recover)

    def test_publish_jobs_run_in_the_production_environment(self):
        text = self._read("publish-pipeline.yml")
        self.assertGreaterEqual(text.count("environment: production"), 2)

    def test_publication_entry_points_are_owner_only(self):
        release = self._read("release.yml")
        recover = self._read("recover-release.yml")
        self.assertIn("if: github.actor == github.repository_owner", release)
        self.assertIn("if: github.actor == github.repository_owner", recover)

    def test_esp_component_archive_paths_are_normalized(self):
        text = self._read("publish-pipeline.yml")
        self.assertIn("sed 's#^\\./##'", text)
        self.assertIn('normalized = $0', text)
        self.assertIn('sub(/^\\.\\//, "", normalized)', text)
        self.assertIn('tar -xzOf "$archive" "$manifest_member"', text)
        self.assertNotIn('tar -xzOf "$archive" ./idf_component.yml', text)
        self.assertIn(
            r're.search(r"(?m)^version:\s*[\"\x27]?([0-9]+\.[0-9]+\.[0-9]+)'
            r'[\"\x27]?\s*$"', text)
        self.assertIn(
            "for required in idf_component.yml CMakeLists.txt README.md "
            "src/dsmr_parser.c include/dsmr_parser.h; do", text)

    def test_pipeline_packages_the_requested_source_ref(self):
        text = self._read("publish-pipeline.yml")
        self.assertIn("ref: ${{ inputs.source_ref }}", text)
        # The current main HEAD is never packaged: no plain github.sha checkout.
        self.assertNotIn("ref: ${{ github.sha }}", text)

    def test_github_release_job_is_idempotent(self):
        text = self._read("publish-pipeline.yml")
        view = text.find('gh release view "$RELEASE_TAG" --repo "$GITHUB_REPOSITORY"')
        create = text.find('gh release create "$RELEASE_TAG" --repo "$GITHUB_REPOSITORY"')
        self.assertNotEqual(view, -1)
        self.assertNotEqual(create, -1)
        # An existing release is verified (and preserved) before any create.
        self.assertLess(view, create)
        self.assertNotIn('gh release view "$RELEASE_TAG" >/dev/null', text)
        self.assertNotIn('gh release create "$RELEASE_TAG" --title', text)

    def test_classification_patterns_match_build_release_py(self):
        pipeline = self._read("publish-pipeline.yml")
        build_release = (REPO_ROOT / "scripts" / "build_release.py").read_text(
            encoding="utf-8")
        official = r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
        build_tag = official + r"-build-(0|[1-9][0-9]*)"
        self.assertIn(official, pipeline)
        self.assertIn(build_tag, pipeline)
        self.assertIn(official, build_release)
        self.assertIn(build_tag, build_release)

    def test_no_outdated_action_versions_remain(self):
        for name in ["ci.yml", "release.yml", "build-release.yml",
                     "publish-pipeline.yml", "recover-release.yml"]:
            text = self._read(name)
            self.assertNotIn("checkout@v4", text, name)
            self.assertNotIn("setup-python@v5", text, name)
            self.assertNotIn("arduino-lint-action@v1", text, name)

    def test_release_workflow_calls_the_shared_pipeline(self):
        text = self._read("release.yml")
        self.assertIn("uses: ./.github/workflows/publish-pipeline.yml", text)
        self.assertIn("cleanup_builds: true", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)