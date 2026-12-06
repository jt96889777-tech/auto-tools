import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import vscode_build as build


CFG = {"repository": "owner/repo", "branch": "main", "workflow": "build-windows.yml", "artifact": "test"}


def result(code=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class DispatchTests(unittest.TestCase):
    def test_waits_for_first_registration_then_continues(self):
        with patch.object(build, "execute", side_effect=[result(1, stderr="HTTP 404: Not Found"), result(stdout='{"state":"active","id":42}')]) as command, patch.object(build.time, "sleep"), patch.object(build, "say"):
            self.assertEqual(build.wait_for_workflow("gh", CFG)["id"], 42)
            self.assertEqual(command.call_count, 2)

    def test_permission_failure_is_not_retried_as_registration_delay(self):
        with patch.object(build, "execute", return_value=result(1, stderr="HTTP 403: Forbidden")) as command:
            with self.assertRaisesRegex(build.BuildError, "403"): build.wait_for_workflow("gh", CFG)
            self.assertEqual(command.call_count, 1)

    def test_dispatch_404_retries_and_persists_success(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)), patch.object(build, "wait_for_workflow"), patch.object(build.time, "sleep"), patch.object(build, "say"):
            state = {"repository": "owner/repo", "commit": "abc", "request_id": "same-request"}
            with patch.object(build, "execute", side_effect=[result(1, stderr="HTTP 404: workflow not found"), result()]):
                build.dispatch_workflow("gh", CFG, state)
            saved = json.loads((Path(tmp) / ".local-data/windows-build.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "dispatched")
            self.assertEqual(saved["request_id"], "same-request")

    def test_unregistered_workflow_keeps_resumable_state(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)), patch.object(build, "wait_for_workflow", side_effect=build.BuildError("still registering")):
            state = {"repository": "owner/repo", "commit": "abc", "request_id": "r"}
            with self.assertRaises(build.BuildError): build.dispatch_workflow("gh", CFG, state)
            self.assertEqual(state["status"], "waiting_workflow")
            with self.assertRaisesRegex(build.BuildError, "尚未启动"): build.download("gh", CFG, state)

    def test_retry_after_404_dispatches_instead_of_only_waiting_for_artifact(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)):
            state = {"repository": "owner/repo", "commit": "abc", "request_id": "old-request", "status": "waiting_workflow"}
            build.atomic_json(Path(tmp) / ".local-data/windows-build.json", state)
            with patch.object(build, "publish", return_value="abc"), patch.object(build, "dispatch_workflow") as dispatch, patch.object(build, "download", return_value="installer"):
                self.assertEqual(build.build("gh", CFG), "installer")
                self.assertEqual(dispatch.call_count, 1)
                self.assertEqual(dispatch.call_args.args[2]["request_id"], "old-request")

    def test_network_uncertainty_never_blindly_redispatches(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)), patch.object(build, "wait_for_workflow"), patch.object(build, "execute", return_value=result(1, stderr="connection timed out")):
            state = {"repository": "owner/repo", "commit": "abc", "request_id": "r"}
            with self.assertRaises(build.BuildError): build.dispatch_workflow("gh", CFG, state)
            self.assertEqual(state["status"], "dispatch_unknown")
            with patch.object(build, "find_run", side_effect=build.RunNotFound("not indexed")), patch.object(build, "dispatch_workflow") as dispatch:
                with self.assertRaisesRegex(build.BuildError, "未自动重发"): build.resume_build("gh", CFG, state)
                dispatch.assert_not_called()
