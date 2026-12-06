import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import vscode_build as build


OLD = {"repository": "Hjuntian/auto-tools", "branch": "main", "workflow": "build-windows.yml", "artifact": "OzonHelper-Windows"}
NEW = {"login": "jt96889777-tech", "id": 12345}


class AccountSwitchTests(unittest.TestCase):
    def test_wrong_browser_account_is_rejected_before_repository_changes(self):
        def command(args, **kwargs):
            data = json.dumps({"login": "Hjuntian", "id": 1}) if "api" in args else ""
            return subprocess.CompletedProcess(args, 0, data, "")
        with patch.dict(build.os.environ, {}, clear=True), patch.object(build, "execute", side_effect=command):
            with self.assertRaisesRegex(build.BuildError, "账号.*不一致"):
                build.activate_account("gh", NEW["login"])

    def test_switch_creates_new_repo_preserving_origin_and_billing_record(self):
        real_execute = build.execute
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)):
            root = Path(tmp)
            real_execute(["git", "init", "--initial-branch=main"])
            real_execute(["git", "remote", "add", "origin", "https://github.com/Hjuntian/auto-tools.git"])
            build.atomic_json(root / ".vscode/windows-build.json", OLD)
            build.atomic_json(root / ".local-data/windows-build.json", {"repository": OLD["repository"], "status": "blocked_billing"})
            (root / "source.txt").write_text("preserve my work", encoding="utf-8")
            commands = []
            def command(args, **kwargs):
                commands.append(args)
                if args[0] != "gh": return real_execute(args, **kwargs)
                if "create" in args: return subprocess.CompletedProcess(args, 0, "", "")
                return subprocess.CompletedProcess(args, 1, "", "HTTP 404: Not Found")
            with patch.object(build, "execute", side_effect=command), patch.object(build, "say"):
                cfg = build.switch_build_repository("gh", NEW)
            self.assertEqual(cfg["repository"], "jt96889777-tech/auto-tools")
            self.assertEqual(cfg["account"], NEW["login"])
            self.assertEqual(real_execute(["git", "remote", "get-url", "origin"]).stdout.strip(), "https://github.com/Hjuntian/auto-tools.git")
            self.assertEqual(real_execute(["git", "remote", "get-url", cfg["remote"]]).stdout.strip(), "https://github.com/jt96889777-tech/auto-tools.git")
            self.assertEqual(json.loads((root / ".local-data/windows-build.json").read_text(encoding="utf-8"))["status"], "blocked_billing")
            self.assertEqual((root / "source.txt").read_text(encoding="utf-8"), "preserve my work")
            self.assertEqual(len(list((root / ".local-data/account-switches").glob("*/previous-build.json"))), 1)
            self.assertTrue(any(command[:3] == ["gh", "repo", "create"] for command in commands))
            self.assertFalse(any("push" in command for command in commands))

    def test_existing_nonempty_new_repo_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)):
            build.atomic_json(Path(tmp) / ".vscode/windows-build.json", OLD)
            def command(args, **kwargs):
                if "--show-toplevel" in args: value = tmp
                elif "--show-current" in args: value = "main"
                elif "branches?per_page=1" in args[-1]: value = '[{"name":"main"}]'
                elif "api" in args: value = '{}'
                else: raise AssertionError("不能修改现有非空仓库")
                return subprocess.CompletedProcess(args, 0, value, "")
            with patch.object(build, "execute", side_effect=command):
                with self.assertRaisesRegex(build.BuildError, "已有提交"):
                    build.switch_build_repository("gh", NEW)
            self.assertEqual(build.config(), OLD)

    def test_cannot_select_repo_owned_by_old_or_unrelated_account(self):
        with patch.object(build, "config", return_value=OLD), patch.object(build, "execute") as execute:
            with self.assertRaises(build.BuildError):
                build.switch_build_repository("gh", NEW, "Hjuntian/auto-tools")
            execute.assert_not_called()

    def test_publish_targets_selected_remote(self):
        cfg = dict(OLD, repository="jt96889777-tech/auto-tools", remote="ozon-build-jt96889777-tech")
        commands = []
        def command(args, **kwargs):
            commands.append(args)
            return subprocess.CompletedProcess(args, 0, "abc" if args[-1] == "HEAD" else "", "")
        with patch.object(build, "connect_repo"), patch.object(build, "execute", side_effect=command), patch.object(build, "say"):
            self.assertEqual(build.publish("gh", cfg), "abc")
        push = next(command for command in commands if "push" in command)
        self.assertIn("ozon-build-jt96889777-tech", push)
        self.assertNotIn("origin", push)
