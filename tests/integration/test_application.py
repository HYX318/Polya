"""Exercise the HTTP handler, real filesystem and (when installed) TeX on a copy."""

import json
import os
import shutil
import subprocess
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from polya.api.application import Application
from polya.providers.config import api_settings, load_project_env
from polya.review.demo import demo_call

from tests import ROOT
from tests.fixtures.http import HTTPClient
from tests.fixtures.polish import accepted_review, rejection


class EditorIntegration(HTTPClient, unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = Application(Path(self.tmp.name) / "app")
        self.session = self.call("GET", "/api/session")
        self.project = self.call("POST", "/api/workspaces", {"path": self.session["example"]})
        self.route = "/api/workspaces/" + self.project["id"]

    def api(self, method, path, body=None, **kwargs):
        return self.call(method, self.route + "/" + path, body, **kwargs)

    def test_native_folder_choice_and_cancel(self):
        path = str(self.app.example)
        with patch("polya.api.picker.sys.platform", "darwin"), patch("polya.api.picker.subprocess.run") as launch:
            self.call("POST", "/api/pick-folder", {}, auth=False, status=403)
            launch.assert_not_called()
            launch.return_value = subprocess.CompletedProcess([], 0, (path + "\n").encode(), b"")
            choice = self.call("POST", "/api/pick-folder", {})
            self.assertEqual(launch.call_args.args[0][0], "/usr/bin/osascript")
            self.assertEqual(self.call("POST", "/api/workspaces", choice)["path"], path)
            launch.return_value = subprocess.CompletedProcess([], 0, b"\n", b"")
            self.assertEqual(self.call("POST", "/api/pick-folder", {}), {"path": None})

    def test_select_deep_main_and_index_nested_input(self):
        root = Path(self.tmp.name) / "manuscript"
        directory = root.joinpath(*(f"卷 {i}" for i in range(12)))
        directory.mkdir(parents=True)
        (root / "main.tex").write_text(r"\documentclass{letter}\begin{document}Letter\end{document}")
        main = directory / "论文.tex"
        main.write_text(r"\documentclass{article}\begin{document}\input{level0}\end{document}")
        for n in range(12):
            (directory / f"level{n}.tex").write_text(r"\input{level%d}" % (n + 1))
        chapter = directory / "level12.tex"
        chapter.write_text(r"\begin{lemma}\label{lem:deep}Deep.\end{lemma}")
        project = self.call("POST", "/api/workspaces", {"path": str(root)})
        with patch("polya.api.picker.sys.platform", "darwin"), patch("polya.api.picker.subprocess.run") as launch:
            launch.return_value = subprocess.CompletedProcess([], 0, (str(main) + "\n").encode(), b"")
            choice = self.call("POST", "/api/pick-folder", {"kind": "file"})
            self.assertIn("file", launch.call_args.args[0])
        opened = self.call("POST", "/api/workspaces", choice)
        self.assertEqual(project["id"], opened["id"])
        self.assertNotEqual(project["main_id"], opened["main_id"])
        base = "/api/workspaces/" + opened["id"]
        outline = self.call("GET", base + "/outline")
        span = outline["claims"][0]["statement"][0]
        self.assertEqual(span["path"], chapter.relative_to(root).as_posix())
        self.assertEqual(self.call("GET", base + "/files/" + span["file_id"])["text"], chapter.read_text())
        direct = self.call("POST", "/api/workspaces", {"path": str(chapter)})
        self.assertEqual(direct["focus_id"], span["file_id"])
        self.assertEqual(direct["id"], project["id"])
        self.assertEqual(self.call("GET", base)["main_id"], opened["main_id"])
        self.call("DELETE", base)
        fresh = self.call("POST", "/api/workspaces", choice)
        self.assertEqual(Path(fresh["path"]), main.parent.resolve())

    def start_task(self, mode="joint", **opts):
        outline = self.api("GET", "outline")
        claim = next(c for c in outline["claims"] if c["id"] == "lem:inner-order")
        proof = claim["proofs"][0]
        params = dict(
            main_id=self.project["main_id"],
            revision=outline["revision"],
            targets=[dict(range_id=proof["id"])],
            mode=mode,
            provider="demo",
            web_search=False,
            instructions="Keep the order of the inner limits.",
        )
        return self.api("POST", "tasks", dict(params, **opts)), proof

    def wait_for_task(self, task):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            task = self.api("GET", "tasks/" + task["id"])
            if task["status"] not in ("queued", "running", "revising", "waiting_author"):
                return task
            time.sleep(0.04)
        self.fail("worker did not finish")

    def test_configured_responses_team_records_each_call_once(self):
        env_file = Path(self.tmp.name) / ".env"
        env_file.write_text(
            "POLYA_PROVIDER=openai\nOPENAI_API_KEY=test-only\nOPENAI_MODEL=from-file\nOPENAI_REASONING_EFFORT=low\n"
        )
        calls = []

        def respond(key, body, cancelled, timeout):
            role = body["text"]["format"]["name"]
            calls.append(role)
            self.assertEqual(key, "test-only")
            self.assertEqual(body["model"], "from-shell")
            self.assertEqual(body["reasoning"]["effort"], "low")
            self.assertNotIn("tools", body)
            result = dict(summary="Test review.", issues=[])
            if role == "writing":
                result["candidates"] = []
            else:
                result.update(decision="clear", patches=[], resolutions=[])
            output = [
                dict(type="message", role="assistant", content=[dict(type="output_text", text=json.dumps(result))])
            ]
            return 200, dict(
                id="resp_" + role,
                model="model-snapshot",
                status="completed",
                output=output,
                usage=dict(
                    input_tokens=10, output_tokens=5, total_tokens=15, output_tokens_details={"reasoning_tokens": 2}
                ),
            )

        with (
            patch.dict(os.environ, {"OPENAI_MODEL": "from-shell"}, clear=True),
            patch("polya.providers.openai_api._post", respond),
        ):
            load_project_env(env_file)
            self.assertEqual(api_settings(), ("from-shell", "low"))
            session = self.call("GET", "/api/session")
            self.assertEqual(session["real_provider"], "openai")
            self.assertTrue(session["providers"]["available"])
            task, _ = self.start_task(mode="language_flow", provider="openai", consent=True)
            done = self.wait_for_task(task)
            self.assertEqual(done["status"], "completed", done["errors"])
            self.assertEqual(calls, ["writing", "verifier"])
            self.assertEqual([entry["role"] for entry in done["usage_calls"]], calls)
            self.assertEqual([entry["response_id"] for entry in done["usage_calls"]], ["resp_writing", "resp_verifier"])
            self.assertTrue(all(e["model"] == "model-snapshot" and e["time"] for e in done["usage_calls"]))
            self.assertEqual(
                done["usage"], dict(input_tokens=20, output_tokens=10, total_tokens=30, reasoning_tokens=4)
            )
            self.assertNotIn("test-only", json.dumps([session, done]))
            with patch.dict(os.environ, {"POLYA_PROVIDER": "codex"}):
                self.api("POST", "tasks/" + done["id"] + "/retry", {"consent": True}, status=409)

    def test_empty_openai_model_still_permits_explicit_offline_polish(self):
        with (
            patch.dict(os.environ, dict(POLYA_PROVIDER="openai", OPENAI_MODEL="", OPENAI_API_KEY="")),
            patch("polya.providers.openai_api._post") as network,
            patch("polya.providers.codex.executable_call") as subscription,
        ):
            session = self.call("GET", "/api/session")
            self.assertFalse(session["providers"]["available"])
            self.assertIn("OPENAI_MODEL", session["providers"]["reason"])
            outline = self.api("GET", "outline")
            target = next(c for c in outline["claims"] if c["id"] == "lem:inner-order")["proofs"][0]
            selection = dict(mode="polish", revision=outline["revision"], targets=[dict(range_id=target["id"])])
            self.api("POST", "tasks", dict(selection, provider="openai", consent=True), status=503)
            task = self.wait_for_task(self.api("POST", "tasks", dict(selection, provider="demo")))
            self.assertEqual(task["status"], "completed")
            self.assertTrue(task["patches"])
            network.assert_not_called()
            subscription.assert_not_called()

    def test_new_default_excludes_reference_files_and_search(self):
        outline = self.api("GET", "outline")
        target = next(c for c in outline["claims"] if c["id"] == "lem:inner-order")["proofs"][0]
        task = self.wait_for_task(
            self.api(
                "POST",
                "tasks",
                dict(
                    provider="demo",
                    revision=outline["revision"],
                    targets=[dict(range_id=target["id"])],
                    web_search=True,
                    reference_ids=["unused-reference"],
                ),
            )
        )
        self.assertEqual(task["mode"], "polish")
        self.assertEqual(task["search"]["status"], "disabled")
        self.assertEqual(set(task["records"]), {"polish"})
        self.assertEqual(task["issues"], [])
        self.assertEqual(task["verification_gate"], "closed")
        self.assertEqual([p["status"] for p in task["patches"]], ["ready"])
        self.assertEqual(task["status"], "completed", task["errors"])

    def mock_skill(self):
        folder = Path(self.tmp.name) / "math-writing"
        (folder / "references").mkdir(parents=True)
        (folder / "SKILL.md").write_text("CUSTOM-SKILL")
        (folder / "references/fang-zhao-paper-style.md").write_text("CUSTOM-STYLE")
        (folder / "references/language-expression-corpus.md").write_text("CUSTOM-CORPUS")
        return str(folder)

    def check_polish_input(self, prompt):
        rules, packet = prompt.rsplit("\n", 1)
        for token in ("CUSTOM-SKILL", "CUSTOM-STYLE", "CUSTOM-CORPUS", "不要审稿"):
            self.assertIn(token, rules)
        self.assertNotIn(self.tmp.name, prompt)
        packet = json.loads(packet)
        self.assertEqual(packet["skill"], "math-writing")
        self.assertNotIn("reports", packet)
        self.assertNotIn("issues", packet)
        self.assertIn("nondecreasing", packet["context"]["sections/limits.tex"])
        self.assertIn("one-sided limits", packet["context"]["sections/limits.tex"])
        self.assertNotIn("intermediate value theorem", str(packet["context"]))
        self.assertNotIn("It is clear", str(packet["context"]))
        self.assertEqual(packet["targets"][0]["id"], "p1")
        self.assertNotIn("target_id", packet["targets"][0])
        return packet

    def test_responses_polish_retries_changed_formula_without_asking_or_writing(self):
        calls = []
        source = self.app.example / "sections/limits.tex"
        original = source.read_bytes()

        def respond(key, body, cancelled, timeout):
            fmt = body["text"]["format"]
            self.assertFalse(body["store"])
            for field in ("tools", "previous_response_id", "conversation"):
                self.assertNotIn(field, body)
            if fmt["name"] == "polish_review":
                packet = json.loads(body["input"].rsplit("\n", 1)[1])
                self.assertNotIn("retry", packet)
                self.assertNotIn("$R<0$", body["input"])
                self.assertEqual(packet["context"], calls[0]["context"])
                self.assertIn("It is clear", packet["passages"][0]["before"])
                self.assertNotIn("It is clear", packet["passages"][0]["after"])
                answer = json.dumps(accepted_review(packet, fmt["schema"]))
            else:
                self.assertEqual(fmt["name"], "polish")
                self.assertEqual(fmt["schema"]["required"], ["edits"])
                self.assertEqual(fmt["schema"]["properties"]["edits"]["items"]["required"], ["id", "text"])
                packet = self.check_polish_input(body["input"])
                text = packet["targets"][0]["text"]
                revised = (
                    text.replace("$R>0$", "$R<0$")
                    if not calls
                    else text.replace("It is clear that the sequence", "The sequence").replace(
                        "monotonicity gives", "monotonicity implies"
                    )
                )
                answer = json.dumps(dict(edits=[dict(id="p1", text=revised)]))
            calls.append(packet)
            output = [dict(type="message", role="assistant", content=[dict(type="output_text", text=answer)])]
            return 200, dict(
                id="resp_" + str(len(calls)),
                model="fixture",
                status="completed",
                output=output,
                usage=dict(input_tokens=4, output_tokens=2, total_tokens=6),
            )

        with (
            patch.dict(
                os.environ,
                {
                    "POLYA_PROVIDER": "openai",
                    "OPENAI_API_KEY": "fixture-key",
                    "OPENAI_MODEL": "fixture",
                    "POLYA_MATH_WRITING_SKILL": self.mock_skill(),
                },
            ),
            patch("polya.providers.openai_api._post", respond),
        ):
            task, _ = self.start_task(mode="polish", provider="openai", consent=True, web_search=True)
            task = self.wait_for_task(task)
        self.assertEqual(task["status"], "completed", task["errors"])
        self.assertEqual(task["skill"], "math-writing")
        self.assertEqual(len(task["skill_digest"]), 64)
        self.assertNotIn("CUSTOM-SKILL", json.dumps(task))
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0]["targets"], calls[1]["targets"])
        self.assertIn("retry", calls[1])
        self.assertEqual(task["usage"]["total_tokens"], 18)
        self.assertEqual([c["role"] for c in task["usage_calls"]], ["polish", "polish", "polish_review"])
        self.assertEqual(task["polish_review"]["calls"], 1)
        self.assertFalse(task["issues"] or task["sources"] or task["feedback"])
        (change,) = task["patches"]
        self.assertEqual(change["before"], task["targets"][0]["text"])
        self.assertEqual(
            change["after"],
            change["before"]
            .replace("It is clear that the sequence", "The sequence")
            .replace("monotonicity gives", "monotonicity implies"),
        )
        self.assertEqual(source.read_bytes(), original)

    @staticmethod
    def fixture_response(payload, index):
        message = dict(type="message", role="assistant", content=[dict(type="output_text", text=json.dumps(payload))])
        return 200, dict(
            id="response_" + str(index),
            status="completed",
            output=[message],
            usage=dict(input_tokens=5, output_tokens=2, total_tokens=7),
        )

    @staticmethod
    def fixture_draft(packet, conclusion="The sequence is bounded."):
        source = packet["targets"][0]["text"]
        text = source.replace("It is clear that the sequence is bounded.", conclusion)
        return dict(edits=[dict(id="p1", text=text.replace("monotonicity gives", "monotonicity implies"))])

    def check_file_polish(self, project, target, context=()):
        self.route = "/api/workspaces/" + project["id"]
        outline = self.api("GET", "outline")
        (span,) = [r for r in outline["whole"] if r["file_id"] == project["focus_id"]]
        self.assertEqual(span["end"], len(target.read_bytes()))
        calls = []

        def respond(key, body, cancelled, timeout):
            fmt = body["text"]["format"]
            packet = json.loads(body["input"].rsplit("\n", 1)[1])
            calls.append(fmt["name"])
            self.assertNotIn("UNRELATED MANUSCRIPT", body["input"])
            for text in context:
                self.assertIn(text, str(packet["context"]))
            if fmt["name"] == "polish":
                (part,) = packet["targets"]
                self.assertEqual(part["path"], span["path"])
                self.assertEqual(part["text"].encode(), target.read_bytes())
                answer = self.fixture_draft(packet)
            else:
                (part,) = packet["passages"]
                self.assertEqual(part["before"].encode(), target.read_bytes())
                answer = accepted_review(packet, fmt["schema"])
            return self.fixture_response(answer, len(calls))

        request = dict(
            main_id=project["main_id"],
            revision=outline["revision"],
            mode="polish",
            provider="openai",
            consent=True,
            review_scope="selected",
            targets=[dict(range_id=span["id"])],
        )
        with (
            patch.dict(
                os.environ,
                dict(
                    POLYA_PROVIDER="openai",
                    OPENAI_API_KEY="test",
                    OPENAI_MODEL="fixture",
                    POLYA_MATH_WRITING_SKILL=self.mock_skill(),
                ),
            ),
            patch("polya.providers.openai_api._post", respond),
        ):
            task = self.wait_for_task(self.api("POST", "tasks", request))
        self.assertEqual(task["status"], "completed", task["errors"])
        self.assertEqual(calls, ["polish", "polish_review"])
        self.assertEqual([r["file_id"] for r in task["targets"]], [project["focus_id"]])
        self.assertEqual(task["review_scope"], "selected")
        return task

    def write_and_undo_file(self, task, target, originals):
        route = "tasks/" + task["id"] + "/apply"
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)
        change = self.api("POST", route, dict(version=task["version"], revision=task["revision"], patch_ids=["p1"]))
        expected = originals[target].replace(b"It is clear that the sequence", b"The sequence")
        self.assertNotEqual(expected, originals[target])
        self.assertEqual({p: p.read_bytes() for p in originals}, {**originals, target: expected})
        self.api("POST", "changes/" + change["id"] + "/undo", {})
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)

    def test_standalone_tex_and_directory_without_documentclass(self):
        root = Path(self.tmp.name) / "fragments"
        root.mkdir()
        proof = root / "证明 一.TeX"
        proof.write_bytes(
            ("\\begin{proof}\r\n% 原注释\r\nIt is clear that the sequence is bounded.\r\n\\end{proof}\r\n").encode()
        )
        private = root / "notes.tex"
        private.write_text("UNRELATED MANUSCRIPT")
        originals = {p: p.read_bytes() for p in root.iterdir()}
        folder = self.call("POST", "/api/workspaces", {"path": str(root)})
        self.assertEqual(folder["mains"], [])
        project = self.call("POST", "/api/workspaces", {"path": str(proof)})
        self.assertEqual(project["id"], folder["id"])
        self.assertEqual(project["focus_id"], project["main_id"])
        task = self.check_file_polish(project, proof)
        self.assertEqual(task["context_files"], [])
        self.api("POST", "builds", {"trusted": True}, status=422)
        self.write_and_undo_file(task, proof, originals)
        self.assertEqual(set(root.iterdir()), set(originals))
        reopened = self.call("POST", "/api/workspaces", {"path": str(root)})
        self.assertEqual(reopened["focus_id"], project["focus_id"])

    def test_opening_a_single_file_does_not_expose_a_protected_parent(self):
        root = Path(self.tmp.name)
        paper = root / "proof.tex"
        proof = r"\begin{proof}It is clear that the sequence is bounded.\end{proof}"
        paper.write_text(proof)
        private = root / "private.tex"
        private.write_text("UNRELATED MANUSCRIPT")
        self.call("POST", "/api/workspaces", {"path": str(root)}, status=422)
        project = self.call("POST", "/api/workspaces", {"path": str(paper)})
        self.assertTrue(project["single_file"])
        self.assertEqual(project["path"], str(paper.resolve()))
        task = self.check_file_polish(project, paper)
        self.assertEqual([r["path"] for r in self.api("GET", "files")], ["proof.tex"])
        originals = {p: p.read_bytes() for p in (paper, private)}
        self.write_and_undo_file(task, paper, originals)
        self.app.workspaces.clear()
        self.assertEqual([r["path"] for r in self.api("GET", "files")], ["proof.tex"])

    def test_shared_chapter_prefers_active_main_and_ignores_commented_inputs(self):
        root = Path(self.tmp.name) / "editions"
        root.mkdir()
        for name in ["main", "translation"]:
            (root / (name + ".tex")).write_text(
                r"\documentclass{article}\begin{document}"
                + name
                + "\n% \\input{unrelated}\n"
                + r"\include{shared}\end{document}"
            )
        (root / "shared.tex").write_text(r"\begin{proof}A shared proof.\end{proof}")
        (root / "unrelated.tex").write_text("Unrelated.")
        for name in ["translation", "main"]:
            chosen = self.call("POST", "/api/workspaces", {"path": str(root / (name + ".tex"))})
            shared = self.call("POST", "/api/workspaces", {"path": str(root / "shared.tex")})
            self.assertEqual(shared["main_id"], chosen["main_id"])
            self.assertNotEqual(shared["main_id"], shared["focus_id"])
        other = self.call("POST", "/api/workspaces", {"path": str(root / "unrelated.tex")})
        self.assertEqual(other["main_id"], other["focus_id"])

    def test_standalone_proof_can_include_a_fragment_and_recover_from_bad_selection(self):
        root = Path(self.tmp.name) / "cross-file"
        root.mkdir()
        proof = root / "proof.tex"
        proof.write_text(r"\begin{proof}First step.\input{step}\end{proof}")
        (root / "step.tex").write_text("Last step.")
        (root / "bad.tex").write_bytes(b"\xff")
        project = self.call("POST", "/api/workspaces", {"path": str(proof)})
        self.route = "/api/workspaces/" + project["id"]
        ids = {f["path"]: f["id"] for f in self.api("GET", "files")}
        focused = self.call("PATCH", self.route, {"file_id": ids["step.tex"]})
        self.assertEqual(focused["focus_id"], ids["step.tex"])
        self.assertEqual(focused["main_id"], ids["proof.tex"])
        self.assertEqual(len(self.api("GET", "outline")["default_proof"]), 3)
        self.call("PATCH", self.route, {"file_id": ids["bad.tex"]}, status=415)
        self.assertEqual(self.call("GET", self.route)["focus_id"], ids["step.tex"])
        reopened = self.call("POST", "/api/workspaces", {"path": str(root)})
        self.assertEqual(reopened["focus_id"], ids["step.tex"])
        self.assertEqual(reopened["main_id"], ids["proof.tex"])

    def test_child_file_uses_parent_context_without_editing_nested_inputs(self):
        root = Path(self.tmp.name) / "paper"
        (root / "sections").mkdir(parents=True)
        main = root / "main.tex"
        main.write_text(r"""\documentclass{article}
\begin{document}
\begin{lemma}Every convergent sequence is bounded.\end{lemma}
\input{sections/proof}
\end{document}""")
        proof = root / "sections/proof.tex"
        proof.write_text(r"""\begin{proof}
It is clear that the sequence is bounded.
\input{last}
\end{proof}""")
        (root / "sections/last.tex").write_text("The remaining terms form a finite set.")
        (root / "notes.tex").write_text("UNRELATED MANUSCRIPT")
        (root / "unused.bib").write_text("UNRELATED MANUSCRIPT")
        originals = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
        folder = self.call("POST", "/api/workspaces", {"path": str(root)})
        project = self.call("POST", "/api/workspaces", {"path": str(proof)})
        self.assertEqual(project["main_id"], folder["main_id"])
        self.assertNotEqual(project["focus_id"], project["main_id"])
        task = self.check_file_polish(project, proof, ("Every convergent sequence", "remaining terms"))
        ids = {r["path"]: r["id"] for r in self.api("GET", "files")}
        self.call("PATCH", self.route, {"file_id": ids["unused.bib"]}, status=422)
        switched = self.call("PATCH", self.route, {"file_id": ids["notes.tex"]})
        self.assertEqual(switched["main_id"], ids["notes.tex"])
        self.assertEqual(self.api("GET", "outline")["files"], [ids["notes.tex"]])
        self.api(
            "POST",
            "tasks/" + task["id"] + "/apply",
            dict(version=task["version"], revision=task["revision"], patch_ids=["p1"]),
            status=409,
        )
        restored = self.call("PATCH", self.route, {"file_id": ids["sections/proof.tex"]})
        self.assertEqual(restored["main_id"], folder["main_id"])
        self.write_and_undo_file(task, proof, originals)

    def test_review_uses_its_own_model_checks_exact_final_bytes_and_hides_intermediate_drafts(self):
        from polya.core.contracts.editor import ReviewTask

        from tests.fixtures.contracts import check_shape

        old_path = self.app.example / "sections/limits.tex"
        original = old_path.read_bytes()
        calls = []
        config = dict(
            POLYA_PROVIDER="openai",
            OPENAI_API_KEY="fixture-key",
            POLYA_MATH_WRITING_SKILL=self.mock_skill(),
            OPENAI_MODEL="writer",
            OPENAI_REASONING_EFFORT="low",
            OPENAI_REVIEW_MODEL="reader",
            OPENAI_REVIEW_REASONING_EFFORT="high",
        )

        def respond(key, body, cancelled, timeout):
            fmt = body["text"]["format"]
            role = fmt["name"]
            packet = json.loads(body["input"].rsplit("\n", 1)[1])
            calls.append(role)
            n = len(calls)
            self.assertTrue(fmt["strict"])
            self.assertFalse(body["store"])
            self.assertFalse({"conversation", "previous_response_id", "tools"} & body.keys())
            self.assertEqual(body["model"], "reader" if n % 2 == 0 else "writer")
            self.assertEqual(body["reasoning"]["effort"], "high" if n % 2 == 0 else "low")
            for marker in ("CUSTOM-SKILL", "CUSTOM-STYLE", "CUSTOM-CORPUS"):
                self.assertIn(marker, body["input"])
            self.assertIn("nondecreasing", packet["context"]["sections/limits.tex"])
            if role == "polish":
                if n == 1:
                    # The reviewer must see the same snapshot even if settings change.
                    Path(config["POLYA_MATH_WRITING_SKILL"], "SKILL.md").write_text("REPLACED")
                    os.environ["OPENAI_REVIEW_MODEL"] = "not-this-one"
                    payload = self.fixture_draft(packet, "The sequence diverges.")
                else:
                    self.assertEqual(packet["repair"]["findings"][0]["check"], "conclusion")
                    payload = self.fixture_draft(packet)
            else:
                self.assertNotIn("repair", packet)
                self.assertNotIn("targets", packet)
                self.assertNotIn("reverses the implication", body["input"])
                self.assertEqual(fmt["schema"]["properties"]["rules"]["required"], ["S1", "F1", "E1"])
                if n == 2:
                    payload = rejection(
                        packet, fmt["schema"], "the sequence is bounded.", "The sequence diverges.", check="conclusion"
                    )
                else:
                    self.assertNotIn("The sequence diverges.", body["input"])
                    payload = accepted_review(packet, fmt["schema"])
            return self.fixture_response(payload, n)

        with patch.dict(os.environ, config), patch("polya.providers.openai_api._post", respond):
            task, _ = self.start_task(mode="polish", provider="openai", consent=True)
            done = self.wait_for_task(task)
        self.assertEqual(done["status"], "completed", done["errors"])
        check_shape(ReviewTask, done)
        self.assertEqual(calls, ["polish", "polish_review"] * 2)
        self.assertEqual(done["model"], "writer")
        self.assertEqual(done["review_model"], "reader")
        self.assertEqual(done["polish_review"]["calls"], 2)
        self.assertEqual([e["role"] for e in done["usage_calls"]], calls)
        self.assertEqual([e["model"] for e in done["usage_calls"]], ["writer", "reader"] * 2)
        self.assertEqual(done["usage"]["total_tokens"], 28)
        self.assertFalse(done["issues"] or done["feedback"] or done["sources"])
        for term in ("The sequence diverges.", "reverses the implication", "CUSTOM-SKILL", "fixture-key"):
            self.assertNotIn(term, json.dumps(done))
        self.assertEqual(old_path.read_bytes(), original)
        route = "tasks/" + done["id"] + "/apply"

        def write(task, expected=200):
            return self.api(
                "POST",
                route,
                dict(version=task["version"], revision=task["revision"], patch_ids=["p1"]),
                status=expected,
            )

        changed = self.app.tasks.get(done["wid"], done["id"])
        changed["patches"][0]["after"] += " Unreviewed text."
        with self.app.tasks.lock:
            self.app.tasks.store.save(changed)
        write(changed, 409)
        self.assertEqual(old_path.read_bytes(), original)
        with self.app.tasks.lock:
            restored = dict(done, version=changed["version"])
            self.app.tasks.store.save(restored)
        applied = write(restored)
        self.assertIn("The sequence is bounded.", old_path.read_text())
        self.api("POST", "changes/" + applied["id"] + "/undo", {})
        self.assertEqual(old_path.read_bytes(), original)

    def check_interrupted_review(self, *, cancel):
        path = self.app.example / "sections/limits.tex"
        original = path.read_bytes()
        entered, release = threading.Event(), threading.Event()
        calls = []
        draft = "The sequence remains bounded throughout."

        def respond(key, body, cancelled, timeout):
            fmt = body["text"]["format"]
            packet = json.loads(body["input"].rsplit("\n", 1)[1])
            calls.append(fmt["name"])
            if fmt["name"] == "polish":
                return self.fixture_response(self.fixture_draft(packet, draft), 1)
            entered.set()
            if not release.wait(4):
                raise RuntimeError("review test timed out")
            if not cancel:
                raise RuntimeError("review offline")
            # A successful response can arrive after cancellation.
            return self.fixture_response(accepted_review(packet, fmt["schema"]), 2)

        config = dict(
            POLYA_PROVIDER="openai",
            OPENAI_API_KEY="fixture-key",
            OPENAI_MODEL="fixture",
            POLYA_MATH_WRITING_SKILL=self.mock_skill(),
        )
        with patch.dict(os.environ, config), patch("polya.providers.openai_api._post", respond):
            task, _ = self.start_task(mode="polish", provider="openai", consent=True)
            route = "tasks/" + task["id"]
            try:
                self.assertTrue(entered.wait(3), calls)
                pending = self.api("GET", route)
                self.assertEqual(pending["status"], "running")
                self.assertFalse(pending["patches"] or pending["records"])
                self.assertNotIn(draft, json.dumps(pending))
                if cancel:
                    self.api("POST", route + "/cancel", {})
            finally:
                release.set()
            deadline = time.monotonic() + 4
            while task["id"] in self.app.tasks.tokens and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertNotIn(task["id"], self.app.tasks.tokens)
        done = self.api("GET", route)
        self.assertEqual(calls, ["polish", "polish_review"])
        self.assertEqual(done["status"], "cancelled" if cancel else "failed")
        if not cancel:
            self.assertEqual(done["errors"], {"polish_review": "review offline"})
        self.assertFalse(done["patches"] or done["records"] or done.get("polish_review"))
        self.assertNotIn(draft, json.dumps(done))
        self.api(
            "POST",
            route + "/apply",
            dict(version=done["version"], revision=done["revision"], patch_ids=["p1"]),
            status=409,
        )
        self.assertEqual(path.read_bytes(), original)

    def test_cancellation_discards_late_approval(self):
        self.check_interrupted_review(cancel=True)

    def test_review_disconnect_never_publishes_the_draft(self):
        self.check_interrupted_review(cancel=False)

    def test_codex_polish_returns_an_empty_comparison_for_unchanged_proof(self):
        def answer(role, prompt, signal, *, output_schema):
            self.assertIn("edits", output_schema["properties"])
            self.assertEqual(role, "polish")
            self.check_polish_input(prompt)
            return dict(edits=[]), dict(total_tokens=7)

        with (
            patch.dict(os.environ, {"POLYA_PROVIDER": "codex", "POLYA_MATH_WRITING_SKILL": self.mock_skill()}),
            patch("polya.editor.tasks.capabilities", return_value=dict(available=True)),
            patch("polya.editor.tasks.executable_call", side_effect=answer) as call,
        ):
            task, _ = self.start_task(mode="polish", provider="codex", consent=True)
            done = self.wait_for_task(task)
        self.assertEqual(done["status"], "completed", done["errors"])
        self.assertFalse(done["issues"] or done["patches"] or done["changes"])
        self.assertEqual(done["usage"], dict(total_tokens=7))
        self.assertEqual(call.call_count, 1)

    def test_unavailable_skill_does_not_silently_select_a_different_editor(self):
        outline = self.api("GET", "outline")
        target = next(c for c in outline["claims"] if c["id"] == "lem:sign")["proofs"][0]
        body = dict(
            provider="openai", consent=True, revision=outline["revision"], targets=[dict(range_id=target["id"])]
        )
        with (
            patch.dict(
                os.environ,
                {
                    "POLYA_PROVIDER": "openai",
                    "OPENAI_API_KEY": "fixture-key",
                    "OPENAI_MODEL": "fixture",
                    "POLYA_MATH_WRITING_SKILL": self.tmp.name,
                },
            ),
            patch("polya.providers.openai_api._post") as post,
        ):
            self.assertFalse(self.call("GET", "/api/session")["math_writing"]["available"])
            result = self.api("POST", "tasks", body, status=503)
            self.assertIn("math-writing", str(result))
            post.assert_not_called()

    def test_preview_only_never_grants_write_permission(self):
        task, _ = self.start_task(mode="polish", instructions="仅润色措辞，不要写回。")
        done = self.wait_for_task(task)
        self.assertEqual(done["status"], "completed", done["errors"])
        self.assertEqual(done["edit_scope"], "none")
        self.assertTrue(done["patches"])
        self.api(
            "POST",
            "tasks/" + done["id"] + "/apply",
            dict(ids=["p1"], revision=done["revision"], version=done["version"]),
            status=409,
        )

    def test_dini_default_preview_then_apply_build_undo_and_conflict(self):
        self.project = self.call("POST", "/api/workspaces", {"path": self.session["dini_example"]})
        self.route = "/api/workspaces/" + self.project["id"]
        outline = self.api("GET", "outline")
        (claim,) = outline["claims"]
        self.assertEqual(claim["id"], "thm:dini")
        (proof,) = claim["proofs"]
        paper = self.app.dini_example / "main.tex"
        old = paper.read_bytes()
        options = dict(provider="demo", targets=[dict(range_id=proof["id"])], revision=outline["revision"])
        task = self.wait_for_task(self.api("POST", "tasks", options))
        self.assertEqual(task["status"], "completed", task["errors"])
        self.assertEqual(task["mode"], "polish")
        self.assertEqual(paper.read_bytes(), old)
        (edit,) = task["patches"]
        self.assertEqual(edit["before"].encode(), old[proof["start"] : proof["end"]])
        self.assertIn("single index", edit["after"])
        self.assertEqual(edit["status"], "ready")
        write = dict(patch_ids=[edit["id"]], revision=task["revision"], version=task["version"])
        result = self.api("POST", "tasks/" + task["id"] + "/apply", write)
        self.assertEqual(paper.read_bytes(), old.replace(edit["before"].encode(), edit["after"].encode()))
        if "pdflatex" in self.app.engines:
            built = self.api("POST", "builds", {"trusted": True, "engine": "pdflatex"})
            self.assertEqual(built["status"], "success", built.get("log"))
            pdf = self.call("GET", built["pdf_url"])
            self.assertTrue(pdf.startswith(b"%PDF"))
            if shutil.which("pdfinfo"):
                info = subprocess.check_output(["pdfinfo", "-"], input=pdf).decode()
                self.assertRegex(info, r"Pages:\s+1\b")
        self.api("POST", "changes/" + result["id"] + "/undo", {})
        self.assertEqual(paper.read_bytes(), old)
        fresh = self.wait_for_task(self.api("POST", "tasks", options))
        paper.write_bytes(old + b"\n% simultaneous change\n")
        self.api("POST", "tasks/" + fresh["id"] + "/apply", dict(write, version=fresh["version"]), status=409)
        self.assertTrue(paper.read_text().endswith("% simultaneous change\n"))

    def test_author_discusses_live_issue_then_rechecks_only_that_issue(self):
        self.assertTrue(self.session["issue_replies"])
        release_literature = threading.Event()
        verifier_started = threading.Event()
        release_verifier = threading.Event()
        invocations = []

        def reviewer(role, packet, signal):
            invocations.append((role, packet))
            if role == "literature":
                self.assertTrue(release_literature.wait(6))
            if role == "verifier":
                verifier_started.set()
                self.assertTrue(release_verifier.wait(6))
            result, usage = demo_call(role, packet, signal)
            if role == "referee":
                result["issues"] = [
                    dict(
                        target_id=t["id"],
                        kind="question",
                        headline="区间上的界是否一致？",
                        category="假设",
                        severity="P1",
                        reason="Does the bound hold on this interval?",
                        suggestion="Identify the bound.",
                        impact="The endpoint estimate.",
                        evidence_ids=[],
                    )
                    for t in packet["targets"]
                ]
            return result, usage

        self.app.tasks.invoke = reviewer
        outline = self.api("GET", "outline")
        manuscript = self.app.example / "sections/limits.tex"
        original = manuscript.read_bytes()
        targets = [
            dict(range_id=c["statement"][0]["id"])
            for c in outline["claims"]
            if c["id"] in ("lem:inner-order", "rem:limits")
        ]
        self.assertEqual(len(targets), 2)
        task, _ = self.start_task(targets=targets)
        route = "tasks/" + task["id"]

        def wait_until(predicate):
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                current = self.api("GET", route)
                if predicate(current):
                    return current
                time.sleep(0.02)
            self.fail("discussion did not reach the expected stage")

        try:
            live = wait_until(lambda t: len(t["issues"]) == 2)
            issue, other = live["issues"]
            self.api("POST", route + "/feedback", {"action": "hold_verification"})
            release_literature.set()
            paused = wait_until(lambda t: t["status"] == "waiting_author")
            self.assertEqual(paused["verification_gate"], "waiting")
            self.assertFalse(verifier_started.is_set())
            reply = dict(
                action="reply",
                issue_id=issue["id"],
                text="Use local compactness.",
                version=live["version"],
                client_id="test-first-reply",
            )
            self.api("POST", route + "/feedback", reply)
            stored = self.api("POST", route + "/feedback", reply)
            self.assertEqual(sum(f["text"] == reply["text"] for f in stored["feedback"]), 1)
            self.assertEqual(stored["status"], "waiting_author")
            self.api("POST", route + "/feedback", dict(action="reply", issue_id=other["id"], text="Other issue only."))
            self.api("POST", route + "/feedback", {"action": "resume_verification"})
            self.assertTrue(verifier_started.wait(6))
            late = dict(action="reply", issue_id=issue["id"], text="The constant is uniform in time.")
            self.api("POST", route + "/feedback", late)
            release_verifier.set()
            done = self.wait_for_task(task)
            sent = next(p for role, p in invocations if role == "verifier")
            self.assertIn(reply["text"], json.dumps(sent))
            self.assertNotIn(late["text"], json.dumps(sent))
            receipts = {f["text"]: f["included_by"] for f in done["feedback"]}
            self.assertIn("verifier", receipts[reply["text"]])
            self.assertNotIn("verifier", receipts[late["text"]])

            invocations.clear()
            self.api("POST", route + "/retry", dict(issue_id=issue["id"], targets=targets), status=422)
            checked = self.wait_for_task(self.api("POST", route + "/retry", {"issue_id": issue["id"]}))
            self.assertEqual(checked["status"], "completed", checked["errors"])
            self.assertEqual(checked["review_of"], {"task_id": task["id"], "issue_id": issue["id"]})
            self.assertEqual(checked["edit_scope"], "none")
            self.assertEqual(len(checked["targets"]), 1)
            self.assertFalse(checked["patches"])
            self.assertEqual([role for role, _ in invocations], ["verifier"])
            packet = json.dumps(invocations[0][1])
            self.assertIn(late["text"], packet)
            self.assertNotIn("Other issue only.", packet)
            self.assertEqual(checked["issues"][0]["id"], issue["id"])
            self.assertEqual(checked["issues"][0]["verdict"], "resolved")
            self.assertFalse(self.api("GET", "changes"))
            self.assertEqual(manuscript.read_bytes(), original)
        finally:
            release_literature.set()
            release_verifier.set()
            self.api("POST", route + "/cancel", {})

    def test_main_choice_persists_and_scope_isolated(self):
        self.assertEqual(len(self.project["mains"]), 2)
        cover = next(f for f in self.project["mains"] if "Cover" in f["path"])
        self.call("PATCH", self.route, {"main_id": cover["id"]})
        self.assertFalse(self.api("GET", "outline")["claims"])
        self.app = Application(self.app.data)
        self.assertEqual(self.call("GET", self.route)["main_id"], cover["id"])
        src = self.app.example / "sections/limits.tex"
        self.call("DELETE", self.route, {})
        self.assertTrue(src.exists())
        self.assertEqual(self.call("GET", "/api/workspaces"), [])

    def test_public_lookup_follows_the_proof_citations_and_reports_missing_originals(self):
        title = "Regularity theory for general stable operators: parabolic equations"
        doi = "10.1016/j.jfa.2017.02.015"
        root = Path(self.tmp.name) / "article"
        root.mkdir()
        manuscript = r"""\documentclass{article}
\newtheorem{theorem}{Theorem}
\begin{document}
\begin{theorem}\label{thm:local}A private statement.\end{theorem}
\begin{proof}
Apply \cite[Theorem~1.3]{internal-key}, then \cite[Corollary~3.6]{internal-key}.
\end{proof}
\bibliography{refs}
\end{document}
"""
        (root / "main.tex").write_text(manuscript)
        (root / "refs.bib").write_text(
            "@article{internal-key,\n title={"
            + title
            + "}, author={Fernandez-Real and Ros-Oton}, year={2017}, journal={JFA}, doi={"
            + doi
            + "}\n}"
        )
        project = self.call("POST", "/api/workspaces", {"path": str(root)})
        self.route = "/api/workspaces/" + project["id"]
        outline = self.api("GET", "outline")
        (claim,) = outline["claims"]
        calls = []

        def model(role, packet, signal):
            calls.append((role, packet))
            if role == "search":
                # The first lookup found a different theorem number in the right paper.
                first = sum(r == "search" for r, _ in calls) == 1
                locations = ["Theorem 1.30" if first else "Thm. 1.3", "Corollary 3.6"]
                sources = [
                    dict(
                        id=f"s{n}",
                        target_id="public",
                        title=title,
                        url="https://arxiv.org/pdf/1511.06301",
                        locator=loc,
                        version="author manuscript",
                        access="full_text",
                        relation="related",
                        mapping="The full-space estimate.",
                        excerpt="Let u be any bounded weak solution",
                    )
                    for n, loc in enumerate(locations)
                ]
                return dict(search="searched", queries=[title], sources=sources, summary="Found the paper."), None
            if role == "literature":
                raise ValueError("Simulated literature role failure")
            result, usage = demo_call(role, packet, signal)
            if role == "referee":
                result["issues"] = [
                    dict(
                        target_id=packet["targets"][0]["id"],
                        kind="question",
                        headline="所引定理是否给出这个时间正则性界？",
                        category="文献",
                        severity="P2",
                        reason="Check the cited bound.",
                        suggestion="Consult the theorem.",
                        impact="Time regularity.",
                        evidence_ids=[],
                    )
                ]
            return result, usage

        self.app.tasks.invoke = model
        task = self.wait_for_task(
            self.api(
                "POST",
                "tasks",
                dict(
                    mode="joint",
                    provider="codex",
                    consent=True,
                    web_search=True,
                    revision=outline["revision"],
                    targets=[{"range_id": claim["statement"][0]["id"]}],
                ),
            )
        )
        self.assertEqual(task["status"], "partial")
        request = next(p for r, p in calls if r == "search")
        (citation,) = request["public_citations"]
        self.assertEqual(citation["doi"], doi)
        self.assertEqual(citation["locators"], ["Theorem 1.3", "Corollary 3.6"])
        self.assertFalse(any(s in json.dumps(request) for s in ("private statement", "internal-key", "main.tex")))
        self.assertEqual(task["search"]["status"], "partial")
        self.assertEqual(task["search"]["unverified"], [title + " · Theorem 1.3"])
        self.assertEqual(len(task["search"]["sources"]), 2)
        self.assertEqual(next(p["public_sources"] for r, p in calls if r == "verifier"), task["search"]["sources"])
        (issue,) = task["issues"]
        route = "tasks/" + task["id"] + "/retry"
        body = dict(issue_id=issue["id"], web_search=True)
        self.api("POST", route, body, status=422)  # Codex still requires consent.
        before = len(calls)
        child = self.wait_for_task(self.api("POST", route, dict(body, consent=True)))
        self.assertEqual([r for r, _ in calls[before:]], ["search", "verifier"])
        self.assertEqual(child["search"]["status"], "searched")
        self.assertFalse(child["search"].get("unverified"))
        self.assertEqual(child["patches"], [])
        # The editor can start fresh on the same passage without reopening this citation dispute.
        for payload in (dict(mode="language_flow", issue_id=issue["id"]), {}):
            before = len(calls)
            fresh = self.wait_for_task(self.api("POST", route, dict(payload, consent=True)))
            self.assertEqual(fresh["mode"], "language_flow")
            self.assertEqual([r for r, _ in calls[before:]], ["writing", "verifier"])
            self.assertEqual(fresh["search"]["status"], "disabled")
            self.assertFalse(fresh.get("review_of"))
            self.assertFalse(fresh["issues"])
            self.assertFalse(fresh["sources"])
            self.assertEqual(fresh["targets"][0]["text"], task["targets"][0]["text"])
            if "issue_id" in payload:
                self.assertEqual(fresh["edit_scope"], "none")
        self.assertEqual((root / "main.tex").read_text(), manuscript)

    def test_auth_and_read_only_views(self):
        self.call("GET", self.route + "/files", status=403, auth=False)
        self.call("POST", self.route + "/tasks", {}, headers=["Origin: https://foreign.invalid"], status=403)
        self.api("POST", "builds", {"engine": "pdflatex"}, status=422)
        self.call("GET", "/../polya.py", status=404)
        original = (self.app.example / "sections/limits.tex").read_bytes()
        task, _ = self.start_task(mode="literature")
        task = self.wait_for_task(task)
        self.assertFalse(task["patches"])
        self.assertEqual((self.app.example / "sections/limits.tex").read_bytes(), original)

    def test_static_root_excludes_development_files(self):
        for path in ("/build.js", "/dist/app.js", "/node_modules/typescript/lib/typescript.js", "/%2e%2e/build.js"):
            with self.subTest(path=path):
                self.call("GET", path, status=404, auth=False)
        for path in ("/", "/research.html", "/app.js", "/editor/state.js", "/research/setup.js"):
            with self.subTest(path=path):
                self.assertTrue(self.call("GET", path, auth=False))

    def test_remark_request_reaches_every_role_with_only_direct_context(self):
        self.assertTrue(self.session["scoped_reviews"])
        paper = self.app.example / "sections/limits.tex"
        original = (
            paper.read_bytes()
            + rb"""
\begin{lemma}\label{lem:remote}This remote premise is deliberately unrelated to the review.\end{lemma}
\begin{lemma}\label{lem:direct}The direct premise from Lemma~\ref{lem:remote} is positive.\end{lemma}
\begin{proof}A proof detail outside the requested Remark.\end{proof}
\begin{remark}\label{rem:local}
By Lemma~\ref{lem:direct}, the sign is positive.
\end{remark}
"""
        )
        paper.write_bytes(original)
        packets = []

        def observe(role, packet, signal):
            packets.append((role, json.dumps(packet, ensure_ascii=False)))
            return demo_call(role, packet, signal)

        self.app.tasks.invoke = observe
        outline = self.api("GET", "outline")
        remark = next(c for c in outline["claims"] if c["id"] == "rem:local")["statement"][0]
        attachment = next(f["id"] for f in self.api("GET", "files") if f["path"] == "previous.tex")
        request = dict(
            mode="joint",
            provider="demo",
            revision=outline["revision"],
            reference_ids=[attachment],
            targets=[dict(range_id=remark["id"])],
        )
        self.api("POST", "tasks", dict(request, review_scope="whole"), status=422)
        self.assertFalse(packets)
        task = self.wait_for_task(self.api("POST", "tasks", request))
        self.assertEqual(task["status"], "completed", task["errors"])
        self.assertEqual(task["review_scope"], "selected")
        (target,) = task["targets"]
        self.assertEqual(target["text"].encode(), original[remark["start"] : remark["end"]])
        self.assertEqual(
            {role for role, _ in packets}, {"writing", "literature", "architect", "referee", "editor", "verifier"}
        )
        for role, packet in packets:
            with self.subTest(role=role):
                self.assertIn("the sign is positive", packet)
                self.assertIn("The direct premise", packet)
                self.assertIn("An earlier observation", packet)
                self.assertNotIn("This remote premise", packet)
                self.assertNotIn("A proof detail outside", packet)
                self.assertNotIn("It is clear that the sequence is bounded", packet)
        self.assertFalse(task["changes"])
        self.assertEqual(paper.read_bytes(), original)

    def test_explicit_whole_review_preserves_every_frozen_range(self):
        outline = self.api("GET", "outline")
        request = dict(
            mode="polish",
            provider="demo",
            revision=outline["revision"],
            review_scope="whole",
            targets=[dict(range_id=r["id"]) for r in outline["whole"]],
        )
        task = self.wait_for_task(self.api("POST", "tasks", request))
        self.assertEqual(task["status"], "completed", task["errors"])
        self.assertEqual(task["review_scope"], "whole")
        self.assertEqual({r["range_id"] for r in task["targets"]}, {r["id"] for r in outline["whole"]})

    def test_statement_review_reads_local_assumptions_notation_and_own_proof(self):
        source = self.app.example / "sections/limits.tex"
        paper = r"""\section{First setting}
Let $Z_s:=\{a\}$ denote the stable set in the obsolete setting.

\section{Second setting}
Let $Z_s:=\{p,q\}$ denote the stable profiles for the periodic problem.

\begin{enumerate}
\item\label{hyp:regularity} The reaction is continuously differentiable.
\item\label{hyp:stability} Both endpoints are stable.
\end{enumerate}

\begin{theorem}\label{thm:local}
Under \ref{hyp:regularity} and \ref{hyp:stability}, the platforms belong to $Z_s$.
\end{theorem}
\begin{proof}
Use the endpoint comparison and then pass to the uniform limit.
\end{proof}

\begin{lemma}\label{lem:other}An unrelated result follows.\end{lemma}
\begin{proof}The unrelated proof belongs to the next result.\end{proof}
"""
        source.write_bytes(paper.encode())
        seen = {}

        def inspect(role, packet, signal):
            seen[role] = packet
            return demo_call(role, packet, signal)

        self.app.tasks.invoke = inspect
        outline = self.api("GET", "outline")
        self.assertNotIn("context_passages", outline)
        theorem = next(c for c in outline["claims"] if c["id"] == "thm:local")
        task = self.wait_for_task(
            self.api(
                "POST",
                "tasks",
                dict(
                    mode="joint",
                    provider="demo",
                    revision=outline["revision"],
                    targets=[dict(range_id=theorem["statement"][0]["id"])],
                ),
            )
        )
        self.assertEqual(task["status"], "completed", task["errors"])
        self.assertEqual(set(seen), {"writing", "literature", "architect", "referee", "editor", "verifier"})
        for role, packet in seen.items():
            with self.subTest(role=role):
                (target,) = packet["targets"]
                self.assertEqual(target["range_id"], theorem["statement"][0]["id"])
                background = "\n".join(packet["context"]["files"].values())
                for text in (
                    "stable profiles for the periodic problem",
                    "continuously differentiable",
                    "Both endpoints are stable",
                    "pass to the uniform limit",
                ):
                    self.assertIn(text, background)
                    self.assertNotIn(text, target["text"])
                self.assertNotIn("in the obsolete setting", background)
                self.assertNotIn("unrelated proof", background)
        excerpts = task["context_excerpts"]
        lines = paper.splitlines()
        for phrase in ("stable profiles", "continuously differentiable", "Both endpoints", "uniform limit"):
            line = next(n for n, text in enumerate(lines, 1) if phrase in text)
            self.assertTrue(
                any(e["path"] == "sections/limits.tex" and e["line"] <= line <= e["end_line"] for e in excerpts),
                (phrase, excerpts),
            )
        self.assertEqual(source.read_bytes(), paper.encode())

    def test_conflict_cancel_and_preserved_history(self):
        task, proof = self.start_task()
        task = self.wait_for_task(task)
        self.assertTrue(task["patches"], task)
        edited = self.api("GET", "files/" + proof["file_id"])
        updated = edited["text"] + "\n% external\n"
        (self.app.example / proof["path"]).write_bytes(updated.encode())
        self.api(
            "POST",
            "tasks/" + task["id"] + "/apply",
            {"ids": [task["patches"][0]["id"]], "revision": task["revision"], "version": task["version"]},
            status=409,
        )
        self.assertEqual(updated, self.api("GET", "files/" + proof["file_id"])["text"])
        task2, _ = self.start_task()
        self.api("POST", "tasks/" + task2["id"] + "/cancel", {})
        self.assertEqual(self.wait_for_task(task2)["status"], "cancelled")
        self.app = Application(self.app.data)
        recovered = self.api("GET", "tasks/" + task["id"])
        self.assertTrue(recovered["stale"])
        self.assertTrue(recovered["patches"])
        self.assertEqual(recovered["reading_format"], task["reading_format"])
        self.assertEqual(recovered["reading_claims"], task["reading_claims"])

    @unittest.skipUnless(shutil.which("node"), "requires Node for the frontend preview")
    def test_candidate_preview_matches_only_the_approved_proof(self):
        source = self.app.example / "sections/limits.tex"
        original = source.read_bytes()
        task, proof = self.start_task()
        task = self.wait_for_task(task)
        (target,) = task["targets"]
        (statement,) = task["reading_claims"]
        self.assertIn(r"\newtheorem{lemma}", task["reading_format"]["preamble"])
        self.assertEqual(statement["target_ids"], [target["id"]])
        self.assertIn("Order of the inner limits", statement["statement"])
        self.assertNotIn("Order of the inner limits", target["text"])
        script = """
            import {readFileSync} from "node:fs";
            import {composeDraft} from "./web/static/editor/draft.js";
            import {renderManuscript} from "./web/static/shared/reader.js";
            const task = JSON.parse(readFileSync(0, "utf8"));
            function preview(ids) {
                const draft = composeDraft(task, new Set(ids));
                if (draft.errors.length) throw new Error(draft.errors.join(" "));
                return draft.passages[0].candidate;
            }
            const original = preview([]), candidate = preview(task.patches.map(p => p.id));
            console.log(JSON.stringify({original, candidate, html: renderManuscript(candidate)}));
        """
        preview = json.loads(
            subprocess.check_output(
                ["node", "--input-type=module", "-e", script], input=json.dumps(task).encode(), cwd=ROOT
            )
        )
        self.assertEqual(preview["original"], target["text"])
        self.assertNotEqual(preview["candidate"], preview["original"])
        self.assertIn("<math", preview["html"])
        self.assertIn("The sequence is bounded.", preview["html"])
        self.assertEqual(source.read_bytes(), original)
        change = self.api(
            "POST",
            "tasks/" + task["id"] + "/apply",
            {"ids": [p["id"] for p in task["patches"]], "revision": task["revision"], "version": task["version"]},
        )
        self.assertEqual(
            source.read_bytes(), original[: proof["start"]] + preview["candidate"].encode() + original[proof["end"] :]
        )
        self.api("POST", "changes/" + change["id"] + "/undo", {})
        self.assertEqual(source.read_bytes(), original)

    @unittest.skipUnless(shutil.which("pdflatex"), "requires pdfLaTeX")
    def test_proof_to_verified_patch_pdf_and_undo(self):
        task, proof = self.start_task()
        task = self.wait_for_task(task)
        self.assertEqual(task["status"], "completed", task)
        self.assertEqual(task["provider"], "demo")
        self.assertTrue(task["events"])
        patch = task["patches"][0]
        source = self.app.example / proof["path"]
        original = source.read_bytes()
        change = self.api(
            "POST",
            "tasks/" + task["id"] + "/apply",
            {"ids": [patch["id"]], "revision": task["revision"], "version": task["version"]},
        )
        self.assertEqual(source.read_bytes(), original.replace(patch["before"].encode(), patch["after"].encode()))
        options = {"trusted": True, "engine": "pdflatex"}
        built = self.api("POST", "builds", options)
        self.assertEqual(built["status"], "success", built.get("log"))
        pdf = self.call("GET", built["pdf_url"])
        self.assertTrue(pdf.startswith(b"%PDF-"))
        if shutil.which("pdftotext"):
            extracted = subprocess.check_output(["pdftotext", "-", "-"], input=pdf).decode()
            self.assertIn("The sequence is bounded.", extracted.replace("\n", " "))
            self.assertNotIn("It is clear that", extracted)
        self.assertEqual(
            next(c for c in self.api("GET", "outline")["claims"] if c["id"] == "lem:inner-order")["number"], "2.4"
        )
        source.write_bytes(source.read_bytes() + b"\n% later edit\n")
        self.api("POST", "changes/" + change["id"] + "/undo", {})
        self.assertEqual(source.read_bytes(), original + b"\n% later edit\n")
        source.write_bytes(b"\\undefinedPolyaCommand\n")
        failed = self.api("POST", "builds", options)
        self.assertEqual(failed["status"], "failed")
        self.assertTrue(failed["stale"])
        self.assertEqual(failed["pdf_url"], built["pdf_url"])
        self.assertEqual(self.call("GET", failed["pdf_url"]), pdf)
        self.assertTrue(failed["errors"])
        self.assertFalse(any(self.app.example.rglob("*.aux")))


if __name__ == "__main__":
    unittest.main()
