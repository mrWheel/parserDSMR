#!/usr/bin/env python3
# parserDSMR - automated tests for scripts/publish.py
# Date: 2026-12-21 · Build: 3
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
        self.arduino_version = None
        self.arduino_ok = True
        self.secrets = ("PASS", "configured")
        self.env_protected = ("PASS", "protected")
        self.ci = ("PASS", "ok")
        self.workflow = ("PASS", "present")
        self.tools_missing = set()
        self.confirm = True       # result of the publication confirmation
        self.resume_confirm = True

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
            ("esp_published_versions", self._fake_esp),
            ("pio_latest_version", self._fake_pio),
            ("arduino_indexed_version", self._fake_arduino),
            ("gh_secrets_configured", lambda: self.secrets),
            ("gh_environment_protected", lambda: self.env_protected),
            ("gh_ci_status_for_commit", lambda sha: self.ci),
            ("gh_release_workflow_exists", lambda: self.workflow),
            ("gh_available", lambda: True),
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
        if args[:2] == ["ls-remote", "--tags"]:
            return 0, "\n".join("0" * 40 + "\trefs/tags/" + t for t in st["remote_tags"])
        if args[:2] == ["ls-remote", "origin"]:
            return 0, st["remote_main"] + "\trefs/heads/main"
        return 0, ""

    def _fake_run_command(self, command, cwd=None, env=None):
        cmd = list(command)
        self.run_calls.append(cmd)
        joined = " ".join(cmd)
        if "generate-src.sh" in joined:
            return 0, "regenerated src/"
        if cmd and cmd[0] == "diff":
            return self.diff_rc, ("" if self.diff_rc == 0 else "Files differ")
        for substr, resp in self.canned.items():
            if substr in joined:
                return resp
        return 0, ""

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
            return "UNAVAILABLE", []
        return "PASS", list(self.esp_versions)

    def _fake_pio(self):
        if not self.pio_ok:
            return "UNAVAILABLE", None
        return "PASS", self.pio_latest

    def _fake_arduino(self):
        if not self.arduino_ok:
            return "UNAVAILABLE", None
        return "PASS", self.arduino_version

    # -- helpers ----------------------------------------------------------
    def _make_publish_ready(self, version="1.0.1"):
        """Configure stubs so every publication prerequisite passes."""
        self.git_state.update(branch="main", clean=True,
                              local_main="abc1234", remote_main="abc1234",
                              local_tags=[], remote_tags=[])
        self.esp_versions = ["1.0.0"]      # target version absent everywhere
        self.pio_latest = "1.0.0"
        self.arduino_version = None
        self.diff_rc = 0
        self.secrets = ("PASS", "configured")
        self.env_protected = ("PASS", "protected")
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

    def _snapshot(self):
        snap = {}
        for path in sorted(self.fix.rglob("*")):
            if path.is_file():
                snap[str(path.relative_to(self.fix))] = path.read_bytes()
        return snap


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

    def test_unprotected_environment_blocks_publication(self):
        self._make_publish_ready()
        self.env_protected = ("FAIL", "no protection rules")
        checks = self.publish.publication_prerequisites("1.0.1")
        statuses = {c.name: c.status for c in checks}
        self.assertEqual(statuses["Production environment protected"], "FAIL")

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
        self.arduino_version = None
        state = self.publish.channel_publication_state("1.0.1")
        self.assertEqual(state["espressif"], "NOT_PUBLISHED")
        self.assertEqual(state["platformio"], "PUBLISHED")
        self.assertEqual(state["arduino"], "NOT_PUBLISHED")

    def test_all_published_detected(self):
        self.esp_versions = ["1.0.1"]
        self.pio_latest = "1.0.1"
        self.arduino_version = "1.0.1"
        state = self.publish.channel_publication_state("1.0.1")
        self.assertEqual(set(state.values()), {"PUBLISHED"})

    def test_unavailable_registry_is_not_absence(self):
        self.esp_ok = False
        state = self.publish.channel_publication_state("1.0.1")
        self.assertEqual(state["espressif"], "UNKNOWN")

    def test_published_version_blocks_prepare(self):
        self.esp_versions = ["1.0.1"]
        code, _, err = self._run_cmd(self.publish.cmd_prepare, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("already published", err)


# ===========================================================================
# 18. Safe publication recovery
# ===========================================================================

class TestRecovery(PublishTestBase):
    def _stub_resume_run(self):
        # A release run whose head matches the current commit, with one failed job.
        self.canned["gh run list"] = (0, "555 push completed:failure abc1234\n")
        self.canned["gh run view"] = (
            0, "Pre-release validation=success\n"
               "Publish ESP-IDF component=failure\n"
               "Publish PlatformIO package=success\n"
               "GitHub Release=skipped\n")
        self.canned["gh run rerun"] = (0, "rerun triggered")

    def test_resume_requires_confirmation_and_reruns_failed_jobs(self):
        self._make_publish_ready()
        self.git_state["remote_tags"] = ["v1.0.1"]
        self._stub_resume_run()
        self.resume_confirm = True
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        # Confirmation was requested exactly once.
        self.assertEqual(self.confirm_calls, [("resume", "1.0.1")])
        # The failed job of the SAME run was re-run with --failed.
        self.assertIn(["gh", "run", "rerun", "555", "--failed"], self.run_calls)
        # Per-channel status was reported.
        self.assertIn("Publish ESP-IDF component", out)

    def test_resume_cancelled_does_not_rerun(self):
        self._make_publish_ready()
        self.git_state["remote_tags"] = ["v1.0.1"]
        self._stub_resume_run()
        self.resume_confirm = False
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertIn("cancelled", out.lower())
        self.assertFalse(any("rerun" in " ".join(c) for c in self.run_calls))

    def test_resume_without_remote_tag_reports_nothing_to_recover(self):
        self._make_publish_ready()
        self.git_state["remote_tags"] = []   # tag never pushed
        code, out, _ = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertEqual(code, 0)
        self.assertIn("Nothing was pushed", out)

    def test_resume_stops_when_no_run_matches_commit(self):
        self._make_publish_ready()
        self.git_state["remote_tags"] = ["v1.0.1"]
        self.canned["gh run list"] = (0, "999 push completed:success deadbee\n")  # different sha
        code, out, err = self._run_cmd(self.publish.cmd_resume, "1.0.1")
        self.assertNotEqual(code, 0)
        self.assertIn("Manual investigation", out + err)


if __name__ == "__main__":
    unittest.main(verbosity=2)