import tempfile
import unittest
from pathlib import Path

from app.core.folder_watcher import FolderWatcher


class WatcherTests(unittest.TestCase):
    def test_waits_for_stability_and_archives_after_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); path = root / "input.csv"; path.write_text("a,b\n1,2", encoding="utf-8")
            calls = []; watcher = FolderWatcher(root, calls.append, stability_seconds=0)
            watcher.poll_once(); self.assertEqual(calls, [])
            watcher.poll_once(); watcher.poll_once()
            self.assertEqual(calls, [path.resolve()])
            watcher.acknowledge(path, True)
            self.assertFalse(path.exists())
            self.assertTrue((root / "已处理/input.csv").exists())

    def test_does_not_archive_file_rewritten_during_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); path = root / "input.csv"; path.write_text("a", encoding="utf-8")
            calls = []; watcher = FolderWatcher(root, calls.append, stability_seconds=0)
            watcher.poll_once(); watcher.poll_once(); path.write_text("new data", encoding="utf-8")
            watcher.acknowledge(path, True)
            self.assertTrue(path.exists())
            watcher.poll_once(); watcher.poll_once()
            self.assertEqual(len(calls), 2)

    def test_ignores_temporary_files_and_does_not_retry_forever(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "~$temp.xlsx").write_text("x", encoding="utf-8")
            path = root / "source.csv"; path.write_text("a", encoding="utf-8")
            calls = []; watcher = FolderWatcher(root, calls.append, stability_seconds=0)
            watcher.poll_once(); watcher.poll_once(); watcher.acknowledge(path, False)
            watcher.poll_once(); watcher.poll_once()
            self.assertEqual(calls, [path.resolve()])
            self.assertTrue(path.exists())
