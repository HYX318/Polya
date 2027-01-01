"""Proof-editing contracts. These tests require neither an installed skill nor a model."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from polya.core.errors import Problem
from polya.manuscript.protection import check_polish, protected
from polya.manuscript.workspace import Workspace
from polya.review import polishing
from polya.review.context import review_context

from tests import ROOT

EXAMPLE = ROOT / "examples" / "dini"


def target(text, key="t1", **metadata):
    return dict(id=key, path="main.tex", text=text, **metadata)


def answer(text, pid="p1"):
    return dict(edits=[dict(id=pid, text=text)])


class ProofEdits(unittest.TestCase):
    def test_default_skill_and_both_references_are_required(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"CODEX_HOME": "unused"}, clear=True):
            os.environ["CODEX_HOME"] = directory
            folder = Path(directory) / "skills/math-writing"
            (folder / "references").mkdir(parents=True)
            for name in polishing.SKILL_FILES:
                self.assertIn(name, polishing.skill_info()["reason"])
                (folder / name).write_text("fixture " + name)
            self.assertTrue(polishing.skill_info()["available"])
            loaded = polishing.load_skill()
            self.assertNotIn(directory, loaded)
            for name in polishing.SKILL_FILES:
                self.assertIn("fixture " + name, loaded)
            os.environ["POLYA_MATH_WRITING_SKILL"] = str(folder / "SKILL.md")
            self.assertEqual(polishing.load_skill(), loaded)

    def test_clean_proof_and_new_wraps_are_noops(self):
        t = target("\\begin{proof}\nThe result follows from $a=b$.\n\\end{proof}")
        for result in [dict(edits=[]), answer(t["text"]), answer(t["text"].replace("from ", "from\n"))]:
            self.assertEqual(polishing.polish([t], {}, "", Mock(return_value=result)), [])

    def test_reindented_display_has_original_bytes_without_an_extra_model_call(self):
        display = "\\[\r\n    f(x) = x.\r\n\\]"
        before = target("It is easy to see that\r\n" + display)
        reformatted = answer("Thus\n\\[\nf(x) = x.\n\\]")
        (edit,) = polishing.polish([before], {}, "", lambda packet: reformatted, retries=0)
        self.assertEqual(edit["after"], "Thus\r\n" + display)

    def test_output_must_stay_inside_proof(self):
        proof = r"\begin{proof}The assertion follows.\end{proof}"
        for extra in ("Here is my revision.\n" + proof, proof + "\nThis proof needs work."):
            with self.assertRaises(Problem):
                polishing.polish([target(proof)], {}, "", Mock(return_value=answer(extra)), retries=0)

    def test_formulas_and_comments_cannot_replace_an_entire_argument(self):
        for prose, rest in [("This follows by induction.", ""), ("由紧性可知，", "$K=U_N$。% preserved comment\n")]:
            original = r"\begin{proof}" + prose + rest + r"\end{proof}"
            skeleton = original.replace(prose, "")
            with self.assertRaisesRegex(Problem, "文字推导"):
                polishing.polish([target(original)], {}, "", Mock(return_value=answer(skeleton)), retries=0)
            self.assertEqual(polishing.polish([target(skeleton)], {}, "", Mock(return_value=answer(skeleton))), [])

    def test_multiple_targets_keep_order_and_original_boundaries(self):
        targets = [target("  \r\n原文一。\r\n第二句。\r\n"), target("  Original.  ", "t2")]
        response = dict(edits=[dict(id="p2", text="Revised."), dict(id="p1", text="改文。\n第二句。")])
        edits = polishing.polish(targets, {}, "", lambda packet: response)
        self.assertEqual([e["target_id"] for e in edits], ["t1", "t2"])
        self.assertEqual([e["after"] for e in edits], ["  \r\n改文。\r\n第二句。\r\n", "  Revised.  "])

    def test_reject_unknown_duplicate_ids_and_commentary(self):
        bad = [
            answer("A change.", "t1"),
            dict(edits=answer("A change.")["edits"] * 2),
            answer("~~~tex\nText.\n~~~"),
            answer("润色后：这是正文。"),
            answer("## Problems\nProof."),
            answer(""),
        ]
        for response in bad:
            with self.subTest(response=response), self.assertRaises(Problem):
                polishing.polish([target("Original.")], {}, "", Mock(return_value=response), retries=0)

    def test_unsafe_or_missing_math_never_reaches_the_preview(self):
        source = r"\begin{proof}By \ref{L}, $x<y$ for all $y$.\end{proof}"
        for old, new in [("<", r"\le"), ("all", "some"), ("{L}", "{X}"), ("$y$", ""), ("proof", "lemma")]:
            attempts = []

            def request(packet, attempts=attempts, old=old, new=new):
                attempts.append(packet)
                return answer(source.replace(old, new))

            with self.subTest(new=new), self.assertRaisesRegex(Problem, "原稿未改动"):
                polishing.polish([target(source)], {}, "", request)
            self.assertEqual(len(attempts), 2)
            self.assertNotIn("retry", attempts[0])
            self.assertIn("p1", attempts[1]["retry"])
            self.assertEqual(attempts[1]["targets"], attempts[0]["targets"])

    def test_transport_failure_is_not_retried(self):
        calls = []

        def fail(packet):
            calls.append(packet)
            raise RuntimeError("unavailable")

        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            polishing.polish([target("Unchanged.")], {}, "", fail)
        self.assertEqual(len(calls), 1)

    def test_strength_and_commands(self):
        check_polish("First of all, for every $x$, we have $x=x$.", "For each $x$, $x=x$.")
        check_polish("It is not difficult to see that $x=x$.", "We have $x=x$.")
        for a, b in [
            ("The limit is not zero.", "The limit is zero."),
            ("The speed is unique.", "The wave is unique."),
            ("The convergence is uniform.", "The convergence is pointwise."),
            ("逐点收敛。", "一致收敛。"),
            (r"The word \verb|old|.", r"The word \verb|new|."),
            ("An argument. % proof", "A proof. % changed"),
        ]:
            with self.subTest(a=a), self.assertRaises(Problem):
                check_polish(a, b)

    def test_example_keeps_every_protected_span_and_explains_the_choice_before_use(self):
        source = (EXAMPLE / "main.tex").read_text()
        proof = source[source.index(r"\begin{proof}") : source.index(r"\end{proof}") + len(r"\end{proof}")]
        (change,) = polishing.polish([target(proof)], {}, "", polishing.demo_edits)
        new = change["after"]
        self.assertEqual(new, (EXAMPLE / "after.tex").read_text().strip())
        self.assertEqual(protected(new), protected(proof))
        self.assertLess(new.index("single index"), new.index("U_n="))
        self.assertLess(new.index("pointwise convergence"), new.index("finite sub"))
        self.assertIn("subcover", new)
        self.assertNotRegex(new, r"\b(?:give|gives|gave|giving|given|crucial|rigorous|successfully)\b")
        self.assertEqual(polishing.polish([target(new)], {}, "", polishing.demo_edits), [])

    def test_show_only_the_changed_proof_within_a_large_selection(self):
        source = (EXAMPLE / "main.tex").read_text()
        selection = source[source.index(r"\begin{theorem}") : source.index(r"\end{document}")]
        (edit,) = polishing.polish([target(selection)], {}, "", polishing.demo_edits)
        self.assertNotIn("theorem", edit["after"])
        self.assertTrue(edit["before"].startswith(r"\begin{proof}"))
        self.assertTrue(edit["after"].endswith(r"\end{proof}"))
        check_polish(source, source.replace(edit["before"], edit["after"]))

    def test_repeated_proofs_and_comment_delimiters_do_not_create_ambiguous_edits(self):
        proof = r"\begin{proof}The result follows.\end{proof}"
        for text in (proof + "\n" + proof, "% " + proof + "\nActual text.", r"\newcommand{\eg}{" + proof + "}"):
            (part,) = polishing.passages([target(text)])
            self.assertEqual(part.before, text)


class ProofContext(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "paper"
        folder.mkdir()
        self.source = r"""\documentclass{article}
\newcommand{\internal}{PREAMBLE}
\begin{document}
\begin{lemma}\label{l:bound}The auxiliary sequence is bounded.\end{lemma}
\begin{proof}Private proof of the lemma.\end{proof}
\begin{theorem}\label{t:goal}The sequence has a convergent subsequence.\end{theorem}
\begin{proof}
By Lemma~\ref{l:bound}, all terms lie in a fixed interval $I$.
\input{middle}
The limit belongs to the closed interval $I$.
\end{proof}
\begin{lemma}\label{l:extra}Private unrelated claim.\end{lemma}
\begin{proof}Private unrelated proof.\end{proof}
\begin{thebibliography}{9}
\bibitem{ref}Private bibliography.
\end{thebibliography}
\end{document}
AFTER-END"""
        self.middle = "前文。 The interval $I$ is compact. Extract a subsequence."
        (folder / "main.tex").write_text(self.source)
        (folder / "middle.tex").write_text(self.middle)
        self.ws = Workspace(folder, "test", Path(tmp.name) / "data")
        self.ids = {f["path"]: f["id"] for f in self.ws.files()}
        self.main = self.ids["main.tex"]
        self.outline = self.ws.outline(self.main)

    def freeze(self, needle):
        fid = self.ids["middle.tex"]
        start = self.middle.encode().index(needle.encode())
        return self.ws.freeze(
            self.main,
            self.outline["revision"],
            [dict(file_id=fid, start=start, end=start + len(needle.encode()), revision=self.outline["revisions"][fid])],
            "polish",
        )

    def packet(self, frozen, scope):
        context = dict(
            outline=self.outline,
            files={"main.tex": self.source, "middle.tex": self.middle, "ref.pdf": "Private attachment."},
            reference_paths=["ref.pdf"],
            previous_suggestions=["Old reports."],
            preferences="Use short sentences.",
        )
        excerpt = review_context(context, frozen["targets"], scope, mode="polish")
        return polishing.packet_for(polishing.passages(frozen["targets"]), excerpt, "保留公式")

    def test_selection_in_input_reads_same_proof_both_sides_and_direct_reference(self):
        needle = "Extract a subsequence."
        frozen = self.freeze(needle)
        packet = self.packet(frozen, "selected")
        self.assertEqual(packet["targets"], [dict(id="p1", path="middle.tex", text=needle)])
        material = json.dumps(packet, ensure_ascii=False)
        for phrase in (
            "a convergent subsequence",
            "all terms",
            "前文",
            "closed interval",
            "auxiliary sequence",
            "short sentences",
            "保留公式",
        ):
            self.assertIn(phrase, material)
        for phrase in ("Private", "PREAMBLE", "AFTER-END", "Old reports"):
            self.assertNotIn(phrase, material)

    def test_whole_manuscript_excludes_bibliography_preamble_and_attachments(self):
        f = self.ws.freeze(
            self.main, self.outline["revision"], [dict(range_id=r["id"]) for r in self.outline["whole"]], "polish"
        )
        packet = self.packet(f, "whole")
        self.assertEqual(packet["context"], {})
        for phrase in ("PREAMBLE", "AFTER-END", "Private bibliography", "Private attachment"):
            self.assertNotIn(phrase, json.dumps(packet))
        self.assertIn("Private unrelated claim", json.dumps(packet))

    def test_partial_formula_selection_is_not_allowed(self):
        with self.assertRaisesRegex(Problem, "选区边界"):
            self.freeze("I$ is compact")

    def test_preamble_and_bibliography_in_other_inputs_are_also_excluded(self):
        main = self.ws.path(self.main)
        (main.parent / "setup.tex").write_text("Private 前言 with labels.")
        (main.parent / "entries.tex").write_text(r"\bibitem{hidden} Private 文献.")
        self.source = self.source.replace(r"\begin{document}", r"\input{setup}\begin{document}")
        self.source = self.source.replace(r"\end{thebibliography}", r"\input{entries}\end{thebibliography}")
        main.write_text(self.source)
        self.outline = self.ws.outline(self.main)
        ranges = [dict(range_id=r["id"]) for r in self.outline["whole"]]
        frozen = self.ws.freeze(self.main, self.outline["revision"], ranges, "polish")
        result = self.packet(frozen, "whole")
        self.assertEqual({r["path"] for r in result["targets"]}, {"main.tex", "middle.tex"})
        for name in ("setup.tex", "entries.tex"):
            span = next(r for r in self.outline["whole"] if r["path"] == name)
            with self.assertRaisesRegex(Problem, "没有可润色的正文"):
                self.ws.freeze(self.main, self.outline["revision"], [dict(range_id=span["id"])], "polish")
