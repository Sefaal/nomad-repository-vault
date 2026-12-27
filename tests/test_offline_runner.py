"""Focused unittest coverage for scripts/offline_checks/run_checks.py.

Loads the real runner (stdlib only, no mocks at import, no sys.path changes)
and covers: default and subset ordering; invalid and duplicate requests
rejected before any launch; a partial failure that still continues on to a
success; a missing standalone PASS line; a timeout; a failed launch plus
scratch-dir cleanup; and that parent environment values survive into the child
while the child's scratch directory disappears. One test is a real fixture-only
CLI invocation (the integration test). ``subprocess`` is stubbed only for the
failure/dispatch/environment cases, never for the real CLI test.
"""
import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "offline_checks" / "run_checks.py"
PASS_LINE = "PASS"


def _load_runner():
    spec = importlib.util.spec_from_file_location("offline_run_checks", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OfflineRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = _load_runner()

    # --- dispatch / ordering -------------------------------------------------
    def test_children_run_from_checkout_root(self):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout="PASS\n", stderr="")) as run:
            for name in self.runner.ORDER:
                with self.subTest(name=name):
                    self.runner._run_check(name)
                    self.assertEqual(Path(run.call_args.kwargs["cwd"]), ROOT)

    def test_default_ordering_is_all_five_in_order(self):
        calls = []
        def fake(name):
            calls.append(name)
            return True, 0.0, None
        with patch.object(self.runner, "_run_check", side_effect=fake):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = self.runner.main([])
        self.assertEqual(rc, 0)
        self.assertEqual(self.runner.ORDER, ["fixture", "go", "npm", "rust", "python"])
        self.assertEqual(calls, self.runner.ORDER)
        self.assertIn("RESULT PASS: 5/5 passed", buf.getvalue())

    def test_subset_ordering_is_given_order(self):
        calls = []
        def fake(name):
            calls.append(name)
            return True, 0.0, None
        with patch.object(self.runner, "_run_check", side_effect=fake):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = self.runner.main(["go", "fixture"])
        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["go", "fixture"], "subset must run in the given order")
        self.assertIn("RESULT PASS: 2/2 passed", buf.getvalue())

    def test_partial_failure_then_success_continues_and_fails(self):
        calls = []
        def fake(name):
            calls.append(name)
            if name == "fixture":
                return False, 0.0, "exit 1: boom"
            return True, 0.0, None
        with patch.object(self.runner, "_run_check", side_effect=fake):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = self.runner.main(["fixture", "go"])
        out = buf.getvalue()
        self.assertEqual(rc, 1)
        self.assertEqual(calls, ["fixture", "go"], "a failure must not stop later checks")
        self.assertIn("FAIL fixture", out)
        self.assertIn("PASS go", out)
        self.assertIn("RESULT FAIL: 1/2 failed", out)

    # --- argument validation before launch ---------------------------------
    def test_invalid_name_rejected_before_launch(self):
        calls = []
        with patch.object(self.runner, "_run_check",
                          side_effect=lambda n: calls.append(n)):
            with self.assertRaises(SystemExit) as ctx:
                self.runner.main(["bogus"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(calls, [], "_run_check must not run for an unknown name")

    def test_duplicate_name_rejected_before_launch(self):
        calls = []
        with patch.object(self.runner, "_run_check",
                          side_effect=lambda n: calls.append(n)):
            with self.assertRaises(SystemExit) as ctx:
                self.runner.main(["fixture", "fixture"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(calls, [], "_run_check must not run for duplicate names")

    # --- _run_check failure modes (subprocess stubbed) ----------------------
    def test_missing_pass_line_is_failure(self):
        proc = subprocess.CompletedProcess(
            args="x", returncode=0, stdout="done but no pass\n", stderr="")
        with patch("subprocess.run", return_value=proc) as run:
            ok, elapsed, reason = self.runner._run_check("fixture")
        self.assertTrue(run.called)
        self.assertFalse(ok)
        self.assertEqual(reason, "missing standalone PASS line")

    def test_timeout_is_failure(self):
        with patch("subprocess.run",
                   side_effect=subprocess.TimeoutExpired(
                       cmd="x", timeout=self.runner.TIMEOUT)):
            ok, elapsed, reason = self.runner._run_check("fixture")
        self.assertFalse(ok)
        self.assertEqual(reason, f"timed out after {self.runner.TIMEOUT}s")

    def test_failed_launch_is_failure_and_scratch_is_cleaned(self):
        captured = {}
        def fake_run(cmd, **kwargs):
            captured["env"] = dict(kwargs.get("env") or {})
            raise OSError("no such executable")
        with patch("subprocess.run", side_effect=fake_run):
            ok, elapsed, reason = self.runner._run_check("fixture")
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("launch error:"))
        self.assertIn("no such executable", reason)
        scratch_home = Path(captured["env"]["HOME"])
        self.assertTrue(scratch_home.name.startswith("offline-fixture-"))
        self.assertFalse(
            scratch_home.exists(),
            "scratch dir must be cleaned even on a failed launch")

    # --- environment + cleanup (subprocess stubbed) ------------------------
    def test_parent_env_survives_and_scratch_disappears(self):
        captured = {}
        def fake_run(cmd, **kwargs):
            captured["env"] = dict(kwargs.get("env") or {})
            return subprocess.CompletedProcess(
                args="cmd", returncode=0, stdout=f"{PASS_LINE}\n", stderr="")
        with patch.dict(os.environ, OFFLINE_RUN_SENTINEL="survive-into-child"):
            with patch("subprocess.run", side_effect=fake_run):
                ok, elapsed, reason = self.runner._run_check("fixture")
        self.assertTrue(ok)
        self.assertIsNone(reason)
        env = captured["env"]
        # A parent environment value must survive into the child env.
        self.assertEqual(env.get("OFFLINE_RUN_SENTINEL"), "survive-into-child")
        # The child gets an isolated scratch HOME (not the parent's), with
        # TMPDIR and CARGO_HOME derived from it.
        scratch_home = Path(env["HOME"])
        self.assertNotEqual(
            env.get("HOME"), os.environ.get("HOME"),
            "child HOME must be isolated from the parent HOME")
        self.assertEqual(env.get("TMPDIR"), env.get("HOME"))
        self.assertEqual(env.get("CARGO_HOME"), str(scratch_home / "cargo-home"))
        self.assertTrue(scratch_home.name.startswith("offline-fixture-"),
                        "child HOME must be a scratch directory")
        # The child scratch directory must be gone once the check returns.
        self.assertFalse(scratch_home.exists(),
                         "child scratch directory must disappear")

    # --- real integration test (no stubs) ----------------------------------
    def test_integration_fixture_only_real_cli(self):
        proc = subprocess.run(
            [sys.executable, "-IB", str(RUNNER), "fixture"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(
            proc.returncode, 0,
            msg=f"stdout={proc.stdout!r}\nstderr={proc.stderr!r}")
        self.assertIn("PASS fixture", proc.stdout)
        self.assertIn("RESULT PASS: 1/1 passed", proc.stdout)


if __name__ == "__main__":
    unittest.main()