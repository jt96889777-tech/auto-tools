import hashlib
import io
import json
import struct
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import vscode_build as build


class VSCodeBuildTests(unittest.TestCase):
    def test_first_login_requests_permission_to_publish_workflow(self):
        commands = []
        def command(args, **kwargs):
            commands.append(args)
            return subprocess.CompletedProcess(args, 1 if "status" in args else 0, "", "")
        with patch.object(build, "install_gh", return_value="gh"), patch.object(build, "execute", side_effect=command), patch.object(build, "say"):
            build.auth_gh()
        self.assertIn("workflow", commands[-1])
        self.assertIn("login", commands[-1])

    def test_existing_login_without_workflow_scope_refreshes_permissions(self):
        commands = []
        def command(args, **kwargs):
            commands.append(args)
            return subprocess.CompletedProcess(args, 0, "", "Token scopes: 'repo', 'read:org', 'gist'" if "status" in args else "")
        with patch.object(build, "install_gh", return_value="gh"), patch.object(build, "execute", side_effect=command), patch.object(build, "say"):
            build.auth_gh()
        self.assertIn("refresh", commands[-1])
        self.assertIn("workflow", commands[-1])

    def test_first_connection_preserves_local_sources_and_readme(self):
        real_execute = build.execute
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); origin = root / "remote"; origin.mkdir()
            real_execute(["git", "init", "--initial-branch=main"], cwd=origin)
            real_execute(["git", "config", "user.name", "Test"], cwd=origin)
            real_execute(["git", "config", "user.email", "test@example.invalid"], cwd=origin)
            (origin / "README.md").write_text("remote placeholder", encoding="utf-8")
            real_execute(["git", "add", "README.md"], cwd=origin)
            real_execute(["git", "commit", "-m", "Initial commit"], cwd=origin)
            workspace = root / "workspace"; workspace.mkdir()
            (workspace / "README.md").write_text("local project documentation", encoding="utf-8")
            (workspace / "app").mkdir(); (workspace / "app/main.py").write_text("local code", encoding="utf-8")
            cfg = {"repository": "owner/repo", "branch": "main"}
            def command(args, **kwargs):
                if args[0] == "fake-gh":
                    return subprocess.CompletedProcess(args, 0, json.dumps({"nameWithOwner": "owner/repo", "visibility": "PRIVATE"}), "")
                if "clone" in args:
                    clone_args = list(args); clone_args[-2] = str(origin)
                    result = real_execute(clone_args, **kwargs)
                    real_execute(["git", "remote", "set-url", "origin", "https://github.com/owner/repo.git"], cwd=Path(clone_args[-1]))
                    return result
                return real_execute(args, **kwargs)
            with patch.object(build, "ROOT", workspace), patch.object(build, "execute", side_effect=command), patch.object(build, "say"):
                build.connect_repo("fake-gh", cfg)
            self.assertEqual((workspace / "README.md").read_text(encoding="utf-8"), "local project documentation")
            self.assertEqual((workspace / "app/main.py").read_text(encoding="utf-8"), "local code")
            self.assertTrue((workspace / ".git").is_dir())
            self.assertIn("README.md", real_execute(["git", "diff", "--name-only"], cwd=workspace).stdout)

    def test_build_and_download_cannot_run_concurrently(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)):
            with build.build_lock():
                with self.assertRaises(build.BuildError):
                    with build.build_lock(): pass
            with build.build_lock(): pass
    def test_source_manifest_excludes_runtime_data_and_includes_build_inputs(self):
        files = {path.relative_to(build.ROOT).as_posix() for path in build.source_files()}
        self.assertIn(".github/workflows/build-windows.yml", files)
        self.assertIn(".vscode/tasks.json", files)
        self.assertIn("assets/fonts/DejaVuSans.ttf", files)
        for path in ["credentials.json", "outputs/report.csv", ".local-data/current.ozonprofile", ".tools/gh/bin/gh", "app/__pycache__/a.pyc", "assets/key.pem", "app/.env"]:
            with self.subTest(path=path): self.assertFalse(build.publishable(path))

    def test_run_matching_does_not_take_latest_unrelated_build(self):
        state = {"commit": "abc", "request_id": "mine"}
        rows = [{"databaseId": 10, "headSha": "abc", "displayTitle": "Windows installer · another"},
                {"databaseId": 11, "headSha": "abc", "displayTitle": "Windows installer · mine", "url": "https://example.com/run/11"}]
        with patch.object(build, "execute", return_value=subprocess.CompletedProcess([], 0, json.dumps(rows), "")):
            self.assertEqual(build.find_run("gh", {"repository": "owner/repo", "workflow": "build.yml"}, state, attempts=1)["databaseId"], 11)
        with patch.object(build, "execute", return_value=subprocess.CompletedProcess([], 0, "[]", "")):
            with self.assertRaises(build.BuildError): build.find_run("gh", {"repository": "owner/repo", "workflow": "build.yml"}, state, attempts=1)

    def test_failed_or_wrong_commit_never_replaces_existing_installer(self):
        cfg = {"repository": "owner/repo", "artifact": "test"}
        for status, sha in [("failure", "abc"), ("success", "another")]:
            with self.subTest(status=status, sha=sha), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp); target = root / "dist/installer/OzonHelper_Setup.exe"
                target.parent.mkdir(parents=True); target.write_bytes(b"previous installer")
                state = {"repository": "owner/repo", "commit": "abc", "request_id": "mine", "run_id": 7}
                def command(args, **kwargs):
                    if "view" in args and "--json" in args:
                        return subprocess.CompletedProcess(args, 0, json.dumps({"headSha": sha, "status": "completed", "conclusion": status, "displayTitle": "Windows installer · mine"}), "")
                    if "download" in args: raise AssertionError("失败任务不能下载")
                    return subprocess.CompletedProcess(args, 0, "", "")
                with patch.object(build, "ROOT", root), patch.object(build, "execute", side_effect=command), patch.object(build, "say"):
                    with self.assertRaises(build.BuildError): build.download("gh", cfg, state)
                self.assertEqual(target.read_bytes(), b"previous installer")

    def test_successful_download_validates_pe_and_writes_commit_receipt(self):
        data = bytearray(100); data[:2] = b"MZ"; struct.pack_into("<I", data, 60, 80); data[80:84] = b"PE\0\0"
        cfg = {"repository": "owner/repo", "artifact": "test"}
        state = {"repository": "owner/repo", "commit": "abc", "request_id": "mine", "run_id": 7}
        def command(args, **kwargs):
            if "view" in args:
                return subprocess.CompletedProcess(args, 0, json.dumps({"headSha": "abc", "status": "completed", "conclusion": "success", "displayTitle": "Windows installer · mine"}), "")
            if "download" in args:
                destination = Path(args[args.index("--dir") + 1]); (destination / "OzonHelper_Setup.exe").write_bytes(data)
            return subprocess.CompletedProcess(args, 0, "", "")
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)), patch.object(build, "execute", side_effect=command), patch.object(build, "say"):
            target = build.download("gh", cfg, state)
            receipt = json.loads((target.parent / "build-info.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["commit"], "abc")
            self.assertEqual(receipt["sha256"], hashlib.sha256(data).hexdigest())

    def test_installer_rejects_non_pe(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.exe"; path.write_text("download failed", encoding="utf-8")
            with self.assertRaises(build.BuildError): build.validate_exe(path)

    def test_cli_bootstrap_checks_checksum_before_installing(self):
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive: archive.writestr("gh_2.0.0_macOS_arm64/bin/gh", b"tool")
        raw = package.getvalue()
        release = {"tag_name": "v2.0.0", "assets": [{"name": "gh_2.0.0_macOS_arm64.zip", "browser_download_url": "archive"},
            {"name": "gh_2.0.0_checksums.txt", "browser_download_url": "checksums"}]}
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "ROOT", Path(tmp)), patch.object(build, "find_gh", return_value=None), patch.object(build.platform, "system", return_value="Darwin"), patch.object(build.platform, "machine", return_value="arm64"), patch.object(build, "say"):
            with patch.object(build, "fetch_bytes", side_effect=[json.dumps(release).encode(), b"incorrect gh_2.0.0_macOS_arm64.zip", raw]):
                with self.assertRaises(build.BuildError): build.install_gh()
            self.assertFalse((Path(tmp) / ".tools/gh/bin/gh").exists())
            digest = hashlib.sha256(raw).hexdigest()
            with patch.object(build, "fetch_bytes", side_effect=[json.dumps(release).encode(), f"{digest} gh_2.0.0_macOS_arm64.zip".encode(), raw]):
                installed = Path(build.install_gh())
                self.assertEqual(installed.read_bytes(), b"tool")

    def test_vscode_tasks_use_process_arguments_and_current_workspace(self):
        value = json.loads((build.ROOT / ".vscode/tasks.json").read_text(encoding="utf-8"))
        for task in value["tasks"]:
            self.assertEqual(task["type"], "process")
            self.assertEqual(task["options"]["cwd"], "${workspaceFolder}")
            self.assertIn("windows", task)
