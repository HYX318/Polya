"""Check actual application payloads against the shared Python/browser contracts."""

import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import get_args, get_type_hints

from polya.api.application import Application
from polya.core.contracts import editor as contract
from polya.core.contracts.typescript import typescript
from polya.review.schemas import CANDIDATE, ISSUE, SOURCE

from tests import ROOT
from tests.fixtures.contracts import check_shape


class EditorContracts(unittest.TestCase):
    def test_generated_types_are_current(self):
        browser = ROOT / "web/contracts.d.ts"
        self.assertEqual(browser.read_text(encoding="utf8"), typescript())

    def test_model_schema_fields_match_browser_types(self):
        for schema, typ in [(ISSUE, contract.RoleIssue), (SOURCE, contract.Source), (CANDIDATE, contract.Proposal)]:
            fields = get_type_hints(typ)
            self.assertEqual(set(fields), set(schema["properties"]))
            for name, spec in schema["properties"].items():
                if "enum" in spec:
                    self.assertEqual(set(get_args(fields[name])), set(spec["enum"]))

    def test_workspace_to_review_and_changes(self):
        with TemporaryDirectory() as data:
            app = Application(Path(data))
            try:
                session = app.dispatch("GET", "/api/session", {})
                check_shape(contract.Session, session)
                project = app.dispatch("POST", "/api/workspaces", {"path": session["example"]})
                check_shape(contract.Workspace, project)
                base = "/api/workspaces/" + project["id"] + "/"
                files = app.dispatch("GET", base + "files", {})
                for entry in files:
                    check_shape(contract.FileEntry, entry)
                check_shape(contract.SourceFile, app.dispatch("GET", base + "files/" + project["main_id"], {}))
                check_shape(contract.Preferences, app.dispatch("GET", base + "preferences", {}))
                check_shape(contract.Build, app.dispatch("GET", base + "builds", {}))
                outline = app.dispatch("GET", base + "outline", {})
                check_shape(contract.Outline, outline)
                proof = next(c for c in outline["claims"] if c["id"] == "lem:inner-order")["proofs"][0]
                task = app.dispatch(
                    "POST",
                    base + "tasks",
                    dict(
                        mode="joint", provider="demo", revision=outline["revision"], targets=[{"range_id": proof["id"]}]
                    ),
                )
                check_shape(contract.ReviewTask, task)
                route = base + "tasks/" + task["id"]
                deadline = time.monotonic() + 7
                while (
                    task["status"] in ("queued", "running", "revising", "waiting_author")
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.04)
                    task = app.dispatch("GET", route, {})
                self.assertEqual(task["status"], "completed", task["summary"])
                check_shape(contract.ReviewTask, task)
                response = app.dispatch(
                    "POST",
                    route + "/apply",
                    dict(ids=[task["patches"][0]["id"]], version=task["version"], revision=task["revision"]),
                )
                check_shape(contract.Change, response["change"])
                check_shape(contract.ReviewTask, response["task"])
                for change in app.dispatch("GET", base + "changes", {}):
                    check_shape(contract.JournalEntry, change)
            finally:
                app.tasks.store.close()
