import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import vscode_build as build


class FailureDiagnosticTests(unittest.TestCase):
    def test_billing_annotation_is_shown_without_fetching_missing_logs(self):
        cfg = {"repository": "owner/repo"}
        message = "The job was not started because your account is locked due to a billing issue."
        def command(args, **kwargs):
            if "/jobs?" in args[-1]: data = {"jobs": [{"conclusion": "failure", "check_run_url": "https://api.github.com/repos/owner/repo/check-runs/123"}]}
            elif "/annotations?" in args[-1]: data = [{"message": message}]
            else: raise AssertionError("不应在 runner 未启动时抓取不存在的日志")
            return subprocess.CompletedProcess(args, 0, json.dumps(data), "")
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)), patch.object(build, "execute", side_effect=command), patch.object(build, "say"):
            state = {"repository": "owner/repo", "run_id": 7}
            with self.assertRaisesRegex(build.BuildError, "计费问题被锁定"):
                build.report_build_failure("gh", cfg, state)
            self.assertEqual(state["status"], "blocked_billing")
            self.assertIn(message, state["failure_annotations"])

    def test_billing_block_prevents_repeated_upload_before_account_recovery(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)):
            build.atomic_json(Path(tmp) / ".local-data/windows-build.json", {"repository": "owner/repo", "status": "blocked_billing"})
            with patch.object(build, "publish") as publish:
                with self.assertRaisesRegex(build.BuildError, "build --fresh"):
                    build.build("gh", {"repository": "owner/repo"})
                publish.assert_not_called()

    def test_annotations_cannot_redirect_authenticated_requests_to_other_repo(self):
        payload = {"jobs": [{"conclusion": "failure", "check_run_url": "https://api.github.com/repos/another/private/check-runs/123"}]}
        with patch.object(build, "execute", return_value=subprocess.CompletedProcess([], 0, json.dumps(payload), "")) as command:
            self.assertEqual(build.failure_annotations("gh", {"repository": "owner/repo"}, 7), [])
            self.assertEqual(command.call_count, 1)
