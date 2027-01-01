"""Persisted data must always describe a complete revision."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from polya.core.errors import Problem
from polya.core.storage import read_json, store_json
from polya.editor.store import TaskStore


class AtomicWrites(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_json_failure_keeps_old_data_and_removes_temporary_file(self):
        path = self.root / "data.json"
        original = {"title": "原文"}
        store_json(path, original, indent=2)
        for stage in ("fsync", "replace"):
            with self.subTest(stage=stage), patch("polya.core.storage.os." + stage, side_effect=OSError):
                with self.assertRaises(OSError):
                    store_json(path, {"title": "修改"})
                self.assertEqual(read_json(path), original)
                self.assertEqual(list(self.root.iterdir()), [path])

    def test_task_version_changes_only_for_successfully_saved_updates(self):
        store = TaskStore(self.root)
        self.addCleanup(store.close)
        store.create(dict(id="task", wid="paper", status="completed", version=1), {}, {})
        task = store.get("paper", "task")
        task["patches"] = [object()]
        with self.assertRaises(TypeError):
            store.save(task)
        self.assertEqual(task["version"], 1)
        self.assertEqual(store.get("paper", "task")["patches"], [])
        task["patches"] = [{"id": "patch"}]
        with self.assertRaises(Problem) as missing:
            store.save(dict(task, wid="another-paper"))
        self.assertEqual(missing.exception.status, 404)
        store.save(task)
        self.assertEqual(task["version"], 2)
        self.assertEqual(store.get("paper", "task"), task)
