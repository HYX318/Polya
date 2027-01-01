"""Workspace-scoped persistence and restart recovery for editor tasks."""

import json
import sqlite3
import threading
from pathlib import Path

from polya.core.errors import Problem
from polya.editor.state import ACTIVE, event


class TaskStore:
    """Keep task snapshots and public lookup results in the original SQLite schema.

    The manager uses this same reentrant lock when updating multiple rows or
    coordinating an in-memory cancellation token with the durable record.
    """

    def __init__(self, data):
        directory = Path(data)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(directory / "tasks.sqlite3"), check_same_thread=False)
        self.db.execute("""CREATE TABLE IF NOT EXISTS tasks
            (id TEXT PRIMARY KEY, wid TEXT NOT NULL, report TEXT, patches TEXT, frozen TEXT, options TEXT)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS public_lookup
            (wid TEXT NOT NULL, cache_key TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(wid,cache_key))""")

        self._recover()

    def _recover(self):
        with self.lock, self.db:
            for (report,) in self.db.execute("SELECT report FROM tasks").fetchall():
                task = json.loads(report)
                if task["status"] in ACTIVE:
                    task["status"] = "partial" if task["records"] else "failed"
                    task["verification_gate"] = "closed"
                    task["version"] += 1
                    task["summary"] = "上次运行被中断。已保留已完成角色的结果，可在核对当前稿件后重试。"
                    event(task, "orchestrator", task["status"], task["summary"])
                    self.db.execute("UPDATE tasks SET report=? WHERE id=?", (json.dumps(task), task["id"]))

    def _row(self, wid, tid):
        row = self.db.execute(
            "SELECT report,patches,frozen,options FROM tasks WHERE wid=? AND id=?", (wid, tid)
        ).fetchone()
        if row is None:
            raise Problem(404, "当前工作空间找不到该任务，请刷新历史。")
        return row

    def get(self, wid, tid):
        with self.lock:
            report, patches, _, _ = self._row(wid, tid)
            return dict(json.loads(report), patches=json.loads(patches))

    def get_frozen(self, wid, tid):
        with self.lock:
            return json.loads(self._row(wid, tid)[2])

    def get_options(self, wid, tid):
        with self.lock:
            return json.loads(self._row(wid, tid)[3])

    def list(self, wid):
        with self.lock:
            return [
                dict(json.loads(row[0]), patches=json.loads(row[1]))
                for row in self.db.execute("SELECT report,patches FROM tasks WHERE wid=? ORDER BY rowid DESC", (wid,))
            ]

    def save(self, task):
        """Expose the next version to callers only after SQLite commits it."""
        with self.lock:
            report = dict(task, version=task["version"] + 1)
            patches = report.pop("patches")
            with self.db:
                result = self.db.execute(
                    "UPDATE tasks SET report=?, patches=? WHERE id=? AND wid=?",
                    (json.dumps(report), json.dumps(patches), task["id"], task["wid"]),
                )
                if result.rowcount != 1:
                    raise Problem(404, "当前工作空间找不到该任务，请刷新历史。")
            task["version"] = report["version"]

    def create(self, task, frozen, options):
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO tasks (id,wid,report,patches,frozen,options) VALUES(?,?,?,?,?,?)",
                (task["id"], task["wid"], json.dumps(task), "[]", json.dumps(frozen), json.dumps(options)),
            )

    def report(self, wid, tid):
        with self.lock:
            row = self.db.execute("SELECT report FROM tasks WHERE wid=? AND id=?", (wid, tid)).fetchone()
            return json.loads(row[0]) if row else None

    def lookup(self, wid, key):
        with self.lock:
            row = self.db.execute("SELECT result FROM public_lookup WHERE wid=? AND cache_key=?", (wid, key)).fetchone()
            return json.loads(row[0]) if row else None

    def cache_lookup(self, wid, key, result):
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO public_lookup VALUES(?,?,?)", (wid, key, json.dumps(result)))

    def close(self):
        with self.lock:
            self.db.close()
