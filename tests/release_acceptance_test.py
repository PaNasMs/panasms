import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ACCEPTANCE = Path(__file__).resolve().parents[1] / "scripts" / "acceptance"
sys.path.insert(0, str(ACCEPTANCE))
import run


class ReleaseAcceptanceTest(unittest.TestCase):
    def test_browser_fixture_changes_invalidate_candidate(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(run, "HERE", Path(directory)):
            script = Path(directory) / "roles.mjs"
            script.write_text("first")
            before = run.runner_digest()
            script.write_text("second")
            self.assertNotEqual(run.runner_digest(), before)

    def setUp(self):
        self.entry = {"run": "https://github.com/PaNasMs/backend/actions/runs/123",
                      "channel": "testing", "tag": "testing-123-2", "sources": {"backend": {"commit": "abc"}}}
        steps = [{"name": name, "conclusion": "success"} for name in (
            "Test backend, PAM bindings and race safety", "Test and build frontend",
            "Build packages and verify their contents")]
        self.build = {"workflowName": "Build PaNasMs", "conclusion": "success", "headSha": "abc",
                      "attempt": 2, "jobs": [{"name": f"build / package ({arch}, runner)",
                                              "steps": steps, "conclusion": "success"}
                                             for arch in ("amd64", "arm64")]}

    def test_selects_signed_attempt_and_detects_historical_browser_gap(self):
        with patch.object(run.subprocess, "check_output", return_value=json.dumps(self.build)) as gh:
            self.assertFalse(run.hosted_checks(self.entry)["browserPassed"])
        command = gh.call_args.args[0]
        self.assertEqual(command[command.index("--attempt") + 1], "2")

    def test_skipped_required_suite_fails_a_green_build(self):
        self.build["jobs"][0]["steps"][1]["conclusion"] = "skipped"
        with patch.object(run.subprocess, "check_output", return_value=json.dumps(self.build)):
            with self.assertRaisesRegex(ValueError, "Incomplete amd64"):
                run.hosted_checks(self.entry)

    def test_skipped_browser_step_does_not_count_as_acceptance(self):
        self.build["jobs"].append({"name": "build / Browser acceptance", "conclusion": "success",
                                   "steps": [{"name": "Test packaged local login, operation confirmations and system updates",
                                              "conclusion": "skipped"}]})
        with patch.object(run.subprocess, "check_output", return_value=json.dumps(self.build)):
            with self.assertRaisesRegex(ValueError, "browser"):
                run.hosted_checks(self.entry)

    def test_cannot_reuse_vm_evidence_across_candidates_or_without_browser(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "pre-install.json"
            checks = {"build": {"status": "passed", "details": {"browserPassed": False}},
                      "disposable-vm": {"status": "passed", "details": {"status": "passed", "checks": {"baseline": {"architecture": "amd64"}}}}}
            run.private_report(path, {"status": "candidate-passed", "candidate": "first", "runner": run.runner_digest(), "checks": checks})
            with self.assertRaisesRegex(ValueError, "match"):
                run.reuse_candidate(path, "second")
            with self.assertRaises(KeyError):
                run.reuse_candidate(path, "first")
            checks["browser-fixture"] = {"status": "passed"}
            run.private_report(path, {"status": "candidate-passed", "candidate": "first", "runner": run.runner_digest(), "checks": checks})
            self.assertEqual(run.reuse_candidate(path, "first"), checks)
            with self.assertRaisesRegex(ValueError, "architecture"):
                run.reuse_candidate(path, "first", "arm64")
            path.chmod(0o666)
            with self.assertRaisesRegex(ValueError, "permissions"):
                run.reuse_candidate(path, "first")

    def test_bad_site_replaces_stale_success(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            report = path / "report.json"
            run.private_report(report, {"status": "passed"})
            argv = ["run", "--manifest", "absent", "--packages", ".", "--keyring", "absent",
                    "--version", "1", "--backend-sha", "sha", "--report", str(report),
                    "--site", str(path / "missing.json")]
            with patch.object(sys, "argv", argv):
                self.assertEqual(run.main(), 1)
            self.assertEqual(json.loads(report.read_text())["status"], "failed")

    def test_private_secret_file_is_data_and_preserves_quoted_values(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "account.env"
            path.write_text("export PANASMS_E2E_PASSWORD='a b$1'\n")
            path.chmod(0o600)
            self.assertEqual(run.live_environment(path)["PANASMS_E2E_PASSWORD"], "a b$1")
            path.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "private"):
                run.live_environment(path)

    def test_report_replaces_previous_result_privately(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.json"
            run.private_report(path, {"status": "passed"})
            run.private_report(path, {"status": "incomplete"})
            self.assertEqual(json.loads(path.read_text())["status"], "incomplete")
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
