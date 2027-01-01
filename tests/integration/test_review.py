"""Offline tests. No model, network, or manuscript edits."""

import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from polya.cli import review as h
from polya.providers.codex import cli_activity
from polya.review.schemas import SCHEMAS as WEB_SCHEMAS

from tests.fixtures.polish import accepted_review


def fixture(role, prompt, root):
    result = {"analysis": "checked", "open": []}
    if role == "literature":
        result.update(search="searched", queries=["sample query"], sources=[])
    if role == "editor":
        result.update(proposal="keep")
    if role == "verifier":
        result.update(decision="clear", resolutions=[])
    return result


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paper = self.root / "paper.tex"
        self.paper.write_text(
            r"\begin{thm}\label{T}\ref{L}\end{thm}"
            r"\begin{lem}\label{L}B\end{lem}"
        )
        self.data = h.index(self.paper)
        self.version = h.fingerprint(self.paper, self.data)

    def run_case(self, handler, idea=None):
        return h.review(
            self.paper,
            self.data,
            "idea" if idea else "T",
            self.root / "out",
            self.version,
            handler,
            idea,
            full_review=True,
        )

    def test_batch_api_without_model_stops_before_creating_a_run(self):
        stream = StringIO()
        with (
            patch.object(h, "HOME", self.root),
            patch.object(h, "load_project_env"),
            patch.dict("os.environ", {"POLYA_PROVIDER": "openai", "OPENAI_MODEL": ""}),
            redirect_stderr(stream),
            self.assertRaises(SystemExit) as stop,
        ):
            h.main(["run", "T", "--paper", str(self.paper)])
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("OPENAI_MODEL", stream.getvalue())
        self.assertFalse((self.root / ".runs").exists())

    def test_batch_entry_defaults_to_math_writing_and_independent_review(self):
        source = (
            r"\begin{thm}\label{T}Every convergent sequence is bounded.\end{thm}"
            r"\begin{proof}It is clear that the tail is bounded. "
            r"The remaining terms form a finite set.\end{proof}"
            r"\begin{lem}\label{L}Unrelated private result.\end{lem}"
        )
        self.paper.write_text(source)
        calls = []

        def simulate(role, prompt, schema, **options):
            self.assertIn("Loaded math-writing", prompt)
            self.assertFalse(options["web_search"])
            self.assertNotIn("Unrelated private result", prompt)
            packet = json.loads(prompt.rsplit("\n", 1)[1])
            self.assertEqual(packet["skill"], "math-writing")
            self.assertIn("Every convergent sequence", str(packet["context"]))
            calls.append(role)
            options["on_usage"](dict(usage=dict(total_tokens=15)))
            if role == "polish_review":
                (part,) = packet["passages"]
                self.assertIn("The tail is bounded.", part["after"])
                self.assertIn("It is clear", part["before"])
                self.assertNotIn("retry", packet)
                return accepted_review(packet, schema), dict(total_tokens=15)
            self.assertEqual(schema, WEB_SCHEMAS["polish"])
            (part,) = packet["targets"]
            self.assertNotIn("Every convergent sequence", part["text"])
            return dict(
                edits=[dict(id=part["id"], text=part["text"].replace("It is clear that the tail", "The tail"))]
            ), dict(total_tokens=15)

        with (
            patch.object(h.sys, "argv", ["review.py", "run", "T", "--paper", str(self.paper)]),
            patch.object(h, "HOME", self.root),
            patch.object(h, "load_project_env"),
            patch.object(h, "fingerprint", return_value=self.version),
            patch.object(h, "configured_provider", return_value="openai"),
            patch.dict("os.environ", {"OPENAI_MODEL": "fixture"}),
            patch.object(h, "writing_style", return_value=""),
            patch("polya.review.polishing.load_skill", return_value="Loaded math-writing"),
            patch("polya.providers.openai_api.responses_call", side_effect=simulate),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(h.main(), 0)
        self.assertEqual(calls, ["polish", "polish_review"])
        (run,) = (self.root / ".runs").iterdir()
        manifest = json.loads((run / "manifest.json").read_text())
        self.assertEqual((manifest["mode"], manifest["skill"]), ("polish", "math-writing"))
        self.assertEqual(
            [json.loads(line)["role"] for line in (run / "001/usage.jsonl").read_text().splitlines()], calls
        )
        receipt = json.loads((run / "001/verification.json").read_text())
        self.assertEqual(receipt["rules"], {"S1": "ok"})
        self.assertEqual(len(receipt["digest"]), 64)
        self.assertIn("It is clear", (run / "001/before.tex").read_text())
        self.assertIn("The tail is bounded.", (run / "001/after.tex").read_text())
        self.assertNotIn("复核", (run / "001/review.md").read_text())
        self.assertEqual(self.paper.read_text(), source)

    def test_single_proof_needs_no_label_and_no_command_line_target(self):
        original = r"\begin{proof}It is clear that the sequence is bounded.\end{proof}"
        expected = r"\begin{proof}The sequence is bounded.\end{proof}"
        for heading in ("", r"\begin{theorem}The sequence is bounded.\end{theorem}"):
            source = heading + original
            self.paper.write_text(source)
            with (
                TemporaryDirectory() as home,
                patch.object(h, "HOME", Path(home)),
                patch.object(h, "fingerprint", return_value=self.version),
                patch.object(h, "writing_style", return_value=""),
                redirect_stdout(StringIO()),
            ):
                self.assertEqual(h.main(["run", "--paper", str(self.paper), "--demo"]), 0)
                (run,) = (Path(home) / ".runs").iterdir()
                self.assertEqual((run / "001/before.tex").read_text(), original)
                self.assertEqual((run / "001/after.tex").read_text(), expected)
                self.assertEqual(self.paper.read_text(), source)

    def test_multiple_proofs_do_not_trigger_an_implicit_request(self):
        self.paper.write_text(r"\begin{proof}A.\end{proof}\begin{proof}B.\end{proof}")
        with (
            patch.object(h, "HOME", self.root),
            patch.object(h, "fingerprint", return_value=self.version),
            patch("polya.review.demo.demo_call") as call,
            redirect_stdout(StringIO()) as output,
        ):
            self.assertEqual(h.main(["run", "--paper", str(self.paper), "--demo"]), 2)
            self.assertIn("无法自动选中唯一证明", output.getvalue())
            call.assert_not_called()

    def test_explicit_file_works_without_a_main_and_limits_batch_output_to_that_file(self):
        chapter = self.root / "chapters" / "笔记.tex"
        chapter.parent.mkdir()
        text = (
            r"\begin{proof}It is clear that the sequence is bounded.\end{proof}"
            + "\r\n"
            + r"\input{tail}"
            + "\r\n"
            + r"\begin{proof}A second proof.\end{proof}"
            + "\r\n"
        )
        chapter.write_bytes(text.encode())
        tail = chapter.with_name("tail.tex")
        tail.write_text("Additional notes. Not part of this comparison.")
        self.paper.write_text(r"\documentclass{article}\begin{document}\input{chapters/笔记}\end{document}")
        for args, name in [
            (["--file", str(chapter)], chapter.name),
            (["--paper", str(self.paper), "--file", "chapters/笔记.tex"], "chapters/笔记.tex"),
        ]:
            with (
                self.subTest(args=args),
                TemporaryDirectory() as home,
                patch.object(h, "HOME", Path(home)),
                patch.object(h, "fingerprint", return_value=self.version),
                patch.object(h, "writing_style", return_value=""),
                redirect_stdout(StringIO()),
            ):
                self.assertEqual(h.main(["run", "--demo", *args]), 0)
                (run,) = (Path(home) / ".runs").iterdir()
                self.assertEqual(json.loads((run / "manifest.json").read_text())["target_file"], name)
                self.assertEqual((run / "001/before.tex").read_bytes(), text.encode())
                self.assertEqual(
                    (run / "001/after.tex").read_bytes(),
                    text.replace("It is clear that the sequence", "The sequence").encode(),
                )
                self.assertEqual(chapter.read_bytes(), text.encode())

    def test_file_outside_paper_chain_never_falls_back_to_a_different_target(self):
        other = self.root / "other.tex"
        other.write_text(r"\begin{proof}An independent proof.\end{proof}")
        with (
            patch.object(h, "HOME", self.root),
            patch.object(h, "fingerprint", return_value=self.version),
            patch("polya.review.demo.demo_call") as call,
            redirect_stdout(StringIO()) as output,
        ):
            rc = h.main(["run", "--paper", str(self.paper), "--file", other.name, "--demo"])
            self.assertEqual(rc, 2)
            self.assertIn("不在指定主稿", output.getvalue())
            call.assert_not_called()

    def test_batch_entry_supports_explicit_language_and_flow(self):
        self.paper.write_text(
            r"\begin{lem}\label{T}By \cite{Missing}, the claim follows.\end{lem}"
            r"\begin{lem}\label{L}Unrelated private result.\end{lem}"
        )
        calls = []

        def simulate(role, prompt, schema, **options):
            calls.append(role)
            self.assertFalse(options["web_search"])
            self.assertIn(r"cite{Missing}", prompt)
            self.assertIn("当作已知前提", prompt)
            self.assertNotIn("Unrelated private result", prompt)
            result = fixture(role, prompt, self.root)
            if role == "editor":
                result.update(open=["What does this refer to?"])
            else:
                self.assertIn("editor-1", prompt)
                result.update(resolutions=[dict(id="editor-1", verdict="resolved", reason="Subject now explicit.")])
            usage = dict(total_tokens=15)
            options["on_usage"](dict(model="m", response_id=role, usage=usage))
            return result, usage

        with (
            patch.object(h.sys, "argv", ["review.py", "run", "T", "--language-flow", "--paper", str(self.paper)]),
            patch.object(h, "HOME", self.root),
            patch.object(h, "load_project_env"),
            patch.object(h, "fingerprint", return_value=self.version),
            patch.object(h, "configured_provider", return_value="openai"),
            patch.object(h, "api_settings", return_value=("m", "medium")),
            patch("polya.providers.openai_api.responses_call", side_effect=simulate),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(h.main(), 0)
        self.assertEqual(calls, ["editor", "verifier"])
        (run,) = (self.root / ".runs").iterdir()
        self.assertEqual(json.loads((run / "manifest.json").read_text())["mode"], "language_flow")
        self.assertEqual(len((run / "001/usage.jsonl").read_text().splitlines()), 2)
        report = (run / "001/review.md").read_text()
        self.assertNotIn("文献边界", report)
        self.assertNotIn("检索范围不完整", report)
        self.assertIn("英文建议", report)

    def test_language_codex_verifier_disables_search(self):
        def run(cmd, **options):
            self.assertIn('web_search="disabled"', cmd)
            self.assertNotIn("--search", cmd)
            self.assertIn("--ignore-user-config", cmd)
            self.assertNotEqual(Path(options["cwd"]), self.paper.parent)
            out = Path(cmd[cmd.index("--output-last-message") + 1])
            out.write_text(json.dumps(fixture("verifier", "", self.root)))
            return h.subprocess.CompletedProcess(cmd, 0, "", "")

        with patch.object(h.subprocess, "run", side_effect=run):
            self.assertEqual(
                h.codex("verifier", "selected text", self.paper.parent, full_review=False)["decision"], "clear"
            )

    def test_blind_parallel_then_revise(self):
        barrier = Barrier(3, timeout=5)
        log = []

        def simulate(role, prompt, root):
            log.append(role)
            r = fixture(role, prompt, root)
            if role in h.FIRST:
                self.assertNotIn("OTHER_TESTIMONY", prompt)
                barrier.wait()
                r["analysis"] = "OTHER_TESTIMONY"
            else:
                self.assertIn("OTHER_TESTIMONY", prompt)
            if role == "verifier" and log.count(role) == 1:
                r.update(decision="revise", open=["fix"])
            return r

        self.assertEqual(self.run_case(simulate), [])
        self.assertEqual(log[3:], ["editor", "verifier"] * 2)
        self.assertTrue((self.root / "out/verifier-2.json").exists())
        self.assertEqual(h.fingerprint(self.paper, self.data), self.version)

    def test_limit_and_search(self):
        def simulate(role, prompt, root):
            self.assertIn("test idea", prompt)
            r = fixture(role, prompt, root)
            if role == "literature":
                r.update(search="unavailable", queries=[])
            if role == "verifier":
                r.update(decision="revise")
            return r

        self.assertEqual(len(self.run_case(simulate, "test idea")), 2)
        self.assertFalse((self.root / "out/editor-3.json").exists())

    def test_api_batch_keeps_role_scope_and_meters_each_returned_response(self):
        self.paper.write_text(r"""
\begin{lem}\label{A}Visible premise.\end{lem}
\begin{lem}\label{B}Premise used only by the proof.\end{lem}
\begin{lem}\label{T}Use \ref{A}.\end{lem}
\begin{proof}A private proof argument using \ref{B}.\end{proof}
\begin{lem}\label{C}Unrelated private claim.\end{lem}
""")
        data = h.index(self.paper)
        calls = []

        def simulate(role, prompt, schema, **options):
            self.assertIs(schema, h.SCHEMAS[role])
            self.assertEqual(options["web_search"], role in ("literature", "verifier"))
            self.assertEqual((options["model"], options["reasoning_effort"]), ("test-model", "medium"))
            self.assertIn("Visible premise.", prompt)
            self.assertNotIn("Unrelated private claim.", prompt)
            self.assertEqual("Premise used only by the proof." in prompt, role != "architect")
            self.assertEqual("A private proof argument" in prompt, role != "architect")
            calls.append(role)
            usage = {"input_tokens": 10, "output_tokens": 4, "total_tokens": 14}
            options["on_usage"](dict(response_id=f"resp_{role}_{calls.count(role)}", model="test-model", usage=usage))
            if role == "verifier" and calls.count(role) == 2:
                raise ValueError("simulated incomplete response")
            response = fixture(role, prompt, self.root)
            if role == "verifier":
                response.update(decision="revise")
            return response, usage

        out = self.root / "out"
        with (
            patch.object(h, "configured_provider", return_value="openai"),
            patch.object(h, "api_settings", return_value=("test-model", "medium")),
            patch("polya.providers.openai_api.responses_call", side_effect=simulate),
        ):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                h.review(self.paper, data, "T", out, h.fingerprint(self.paper, data), full_review=True)
        rows = [json.loads(line) for line in (out / "usage.jsonl").read_text().splitlines()]
        self.assertEqual(len(rows), 7)
        self.assertEqual(
            {(r["role"], r["round"]) for r in rows}, {(r, 1) for r in h.SCHEMAS} | {("editor", 2), ("verifier", 2)}
        )
        self.assertTrue(all(r["target"] == "T" for r in rows))
        self.assertEqual(sum(r["usage"]["total_tokens"] for r in rows), 98)

    def test_invalid_result_cannot_pass(self):
        def simulate(role, prompt, root, **options):
            return {} if role == "referee" else fixture(role, prompt, root)

        with patch.object(h, "configured_provider", return_value="codex"), patch.object(h, "codex", simulate):
            with self.assertRaisesRegex(RuntimeError, "referee"):
                self.run_case(None)
        self.assertFalse((self.root / "out/review.md").exists())
        self.assertFalse((self.root / "out/usage.jsonl").exists())

    def test_unavailable_source_and_field_error_locations(self):
        source = dict(
            id="ref",
            target_id="t1",
            title="A public reference",
            url="",
            version="",
            locator="",
            mapping="Only its bibliography entry was supplied.",
            excerpt="",
            access="unavailable",
            relation="unverified",
        )
        result = dict(summary="Original unavailable", issues=[], sources=[source])
        h.validate(result, WEB_SCHEMAS["literature"])
        for field, value in (("title", " "), ("mapping", False), ("access", "wrong")):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, rf"sources\[0\]\.{field}"):
                h.validate(dict(result, sources=[dict(source, **{field: value})]), WEB_SCHEMAS["literature"])
        del source["version"]
        with self.assertRaisesRegex(ValueError, r"sources\[0\]\.version"):
            h.validate(result, WEB_SCHEMAS["literature"])

    def test_cli_search_queries_and_page_lookups_are_distinct(self):
        paper = "https://arxiv.org/pdf/1511.06301"
        missing = "https://example.org/missing"

        def event(action, summary="", **fields):
            return dict(type="item.completed", item=dict(type="web_search", query=summary, action=action, **fields))

        events = [
            event(dict(type="search", query="a DOI")),
            event(dict(type="search", queries=["a DOI", "paper title"])),
            event(
                dict(type="find_in_page", url="turn1view0", pattern="Theorem 1.3"),
                "'Theorem 1.3'",
                results=[dict(url=paper + ".pdf#page=4", content="Theorem 1.3")],
            ),
            event(dict(type="open_page", url=missing), missing, results=[dict(url=missing, error={"status": 404})]),
            event(dict(type="other"), "opaque label"),
            dict(event(dict(type="open_page", url=missing)), type="item.started"),
            dict(type="turn.completed", usage={"input_tokens": 100}),
        ]
        data = "\n".join(json.dumps(e) for e in events).encode()
        usage, queries, opened = cli_activity(data)
        self.assertEqual(queries, ["a DOI", "paper title"])
        self.assertEqual(opened, {paper})
        self.assertEqual(usage, {"input_tokens": 100})

    def test_change_invalidates_result(self):
        self.paper.write_text("new version")
        with self.assertRaisesRegex(RuntimeError, "过期"):
            self.run_case(fixture)

    def test_other_paper_and_order(self):
        claims = self.data["claims"]
        self.assertNotIn("Leslie", h.instructions(claims)[0])
        self.assertEqual(h.order(claims, list(claims)), ["L", "T"])

    def test_candidate_does_not_count_as_direct(self):
        reports = {r: fixture(r, "", None) for r in h.SCHEMAS}
        reports["literature"]["sources"] = [
            dict(
                relation="unverified", title="A", url="https://example.org", locator="abstract", mapping="insufficient"
            )
        ]
        self.assertTrue(h.assessment(reports))

    def test_omitted_objections_and_upstream(self):
        def simulate(role, prompt, root):
            r = fixture(role, prompt, root)
            if role == "referee":
                r["open"] = ["sign"]
            if role in ("editor", "verifier"):
                self.assertIn("referee-1", prompt)
                self.assertIn("upstream issue", prompt)
            if role == "architect":
                self.assertNotIn('"proofs"', prompt)
            return r

        flags = h.review(
            self.paper,
            self.data,
            "T",
            self.root / "out",
            self.version,
            simulate,
            upstream={"L": ["upstream issue"]},
            full_review=True,
        )
        self.assertEqual(len(flags), 2)
        self.assertIn("sign", flags[0])

    def test_resolution_with_reason(self):
        reports = {r: fixture(r, "", None) for r in h.SCHEMAS}
        reports["referee"]["open"] = ["sign"]
        reports["verifier"]["resolutions"] = [dict(id="referee-1", verdict="resolved", reason="position is -ct")]
        self.assertFalse(h.assessment(reports))
        reports["verifier"]["resolutions"] *= 2
        self.assertTrue(h.assessment(reports))


if __name__ == "__main__":
    unittest.main()
