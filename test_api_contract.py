"""Check actual application payloads against the shared Python/browser contracts."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from typing import Literal, Union, get_args, get_origin, get_type_hints
import unittest

import api_contract as contract
from polya import Application
from providers import ISSUE, SOURCE, CANDIDATE


def check_shape(typ, value, path="response"):
    if hasattr(typ, "__required_keys__"):
        if not isinstance(value, dict):
            raise AssertionError(f"{path} must be a JSON object")
        missing = typ.__required_keys__ - value.keys()
        if missing:
            raise AssertionError(f"{path} is missing {missing}")
        for name, field_type in get_type_hints(typ).items():
            if name in value:
                check_shape(field_type, value[name], path + "." + name)
        return
    origin, args = get_origin(typ), get_args(typ)
    if origin is list:
        if not isinstance(value, list):
            raise AssertionError(f"{path} must be an array")
        for i, item in enumerate(value):
            check_shape(args[0], item, f"{path}[{i}]")
    elif origin is dict:
        if not isinstance(value, dict):
            raise AssertionError(f"{path} must be an object")
        for key, item in value.items():
            check_shape(args[0], key, path)
            check_shape(args[1], item, f"{path}[{key}]")
    elif origin is Literal:
        if value not in args:
            raise AssertionError(f"{path} unexpected enum value {value}")
    elif origin is Union:
        for member in args:
            try:
                check_shape(member, value, path)
                return
            except AssertionError:
                pass
        raise AssertionError(f"{path} does not match {typ}")
    elif type(value) is not typ:
        raise AssertionError(f"{path} must have type {typ.__name__}")


class EditorContracts(unittest.TestCase):
    def test_generated_types_are_current(self):
        browser = Path(__file__).parent / "web/contracts.d.ts"
        self.assertEqual(browser.read_text(encoding="utf8"), contract.typescript())

    def test_model_schema_fields_match_browser_types(self):
        for schema, typ in [(ISSUE, contract.RoleIssue), (SOURCE, contract.Source),
                            (CANDIDATE, contract.Proposal)]:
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
                task = app.dispatch("POST", base + "tasks", dict(
                    mode="joint", provider="demo", revision=outline["revision"],
                    targets=[{"range_id": proof["id"]}]))
                check_shape(contract.ReviewTask, task)
                route = base + "tasks/" + task["id"]
                deadline = time.monotonic() + 7
                while task["status"] in ("queued", "running", "revising", "waiting_author") and time.monotonic() < deadline:
                    time.sleep(.04)
                    task = app.dispatch("GET", route, {})
                self.assertEqual(task["status"], "completed", task["summary"])
                check_shape(contract.ReviewTask, task)
                response = app.dispatch("POST", route + "/apply", dict(
                    ids=[task["patches"][0]["id"]], version=task["version"], revision=task["revision"]))
                check_shape(contract.Change, response["change"])
                check_shape(contract.ReviewTask, response["task"])
                for change in app.dispatch("GET", base + "changes", {}):
                    check_shape(contract.JournalEntry, change)
            finally:
                app.tasks.db.close()
