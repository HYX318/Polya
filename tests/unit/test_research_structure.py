"""Synthetic section planning and statement-level reference checks."""

import unittest
from copy import deepcopy

from polya.core.errors import Problem
from polya.research.structure import no_forward_conditions, plan


def group(*lemmas, title="Preliminary results", lead=""):
    return dict(title=title, lemmas=list(lemmas), lead=lead)


class SectionPlanTests(unittest.TestCase):
    def setUp(self):
        self.claims = {
            "A": dict(depends_on=[]),
            "AuxBound": dict(depends_on=[]),
            "L3": dict(depends_on=["AuxBound"]),
            "T": dict(depends_on=["A", "L3"]),
        }

    def test_keeps_mathematical_order_and_lead_without_mutating_the_graph(self):
        sections = [
            group("AuxBound", "L3", title="A priori  estimates", lead=r"Let $u$ be bounded."),
            group("A", title="Hölder continuity"),
        ]
        source = deepcopy((self.claims, sections))
        checked = plan(self.claims, "T", sections)
        self.assertEqual(checked, [dict(sections[0], title="A priori estimates"), sections[1]])
        checked[0]["lemmas"].clear()
        self.assertEqual(source, (self.claims, sections))

    def test_no_empty_or_fictitious_sections_in_a_short_proof(self):
        claims = {"T": dict(depends_on=[])}
        self.assertEqual(plan(claims, "T", []), [])
        for sections in ([group()], [group("T")], [group("ghost")], None):
            with self.subTest(sections=sections), self.assertRaises(Problem):
                plan(claims, "T", sections)

    def test_dependencies_must_precede_use_across_and_within_groups(self):
        for sections in (
            [],
            [group("A")],
            [group("AuxBound", "A", "L3", "T")],
            [group("AuxBound", "A", "L3", "Ghost")],
            [group("AuxBound", "L3", "A", "A")],
            [group("A", "L3", "AuxBound")],
            [group("L3"), group("A", "AuxBound", title="Compactness")],
            [group("AuxBound", "L3"), group("L3", "A", title="Existence")],
        ):
            with self.subTest(sections=sections), self.assertRaises(Problem) as e:
                plan(self.claims, "T", sections)
            self.assertEqual(e.exception.status, 422)
        for key, dep in (("T", "Ghost"), ("T", "T"), ("A", "T"), ("AuxBound", "L3")):
            claims = dict(self.claims, **{key: dict(depends_on=[dep])})
            with self.subTest(key=key, dep=dep), self.assertRaises(Problem):
                plan(claims, "T", [group("AuxBound", "L3", "A")])

    def test_headings_allow_mathematical_topics(self):
        for title in (
            "Preliminary results",
            "A priori estimates",
            "The p-Laplacian",
            "A Poincaré-type inequality",
            "The case of rational speed ratios",
            "L2 estimates",
            "Existence and uniqueness",
            "The strong maximum principle",
        ):
            with self.subTest(title=title):
                self.assertEqual(plan(self.claims, "T", [group("A", "AuxBound", "L3", title=title)])[0]["title"], title)

    def test_rejects_duplicate_or_procedural_headings_and_tex_injection(self):
        for title in (
            "",
            "   ",
            "Introduction",
            "The model and main results",
            "MAIN RESULTS",
            "Main theorem",
            "Notation and main results",
            "Proof of Theorem 1",
            "Proofs of the main results",
            "The model and the main results",
            "Step 2",
            "Why it works",
            "Cases )and( bounds",
            "What can we prove?",
            "Here we prove the theorem",
            "Our proof roadmap",
            "AI workflow",
            "A preliminary result!",
            r"Stability \input{x}",
            "Safety %",
            "Bad\nheading",
            "A ^^^^ trick",
            "L3 and AuxBound",
            "Proof of AuxBound",
            "lem-1_tmp",
            "Preliminary results " * 10,
            "证明步骤",
            "We prove compactness",
            "2. Setup",
        ):
            with self.subTest(title=title), self.assertRaises(Problem) as e:
                plan(self.claims, "T", [group("A", "AuxBound", "L3", title=title)])
            self.assertEqual(e.exception.status, 422)
        with self.assertRaisesRegex(Problem, "标题重复"):
            plan(self.claims, "T", [group("AuxBound"), group("L3", "A", title=" preliminary RESULTS ")])


class StatementReferences(unittest.TestCase):
    def test_conditions_defined_before_use_and_proof_references(self):
        no_forward_conditions(r"""
            In Section~\ref{sec:proof} we prove Theorem~\ref{cl:T}.
            \begin{equation}\label{eq:first}a>b\end{equation}
            \begin{theorem}\label{cl:T}
            Under \eqref{eq:first}, the following statements hold.
            \begin{equation}\label{eq:inside}a+1>b\end{equation}
            In particular, \eqref{eq:inside} implies $a+2>b$.
            % \ref{cl:later}
            \end{theorem}
            \section{Proof}\label{sec:proof}
            \begin{lemma}\label{cl:later}A bound holds.\end{lemma}
            \begin{proof}By Lemma~\ref{cl:later}, the result follows.\end{proof}
        """)

    def test_missing_forward_or_only_commented_out_premises(self):
        for cmd, key in (
            ("eqref", "localprofile"),
            ("eqref", "eq:orbitmodulus"),
            ("ref", "eq:localprofile"),
            ("ref", "hyp:K"),
            ("ref", "def:space"),
            ("ref", "cl:auxiliary"),
            ("ref", "notation:orbit"),
            ("ref", "sec:hidden"),
        ):
            source = r"% \label{KEY}" + "\n" + r"\begin{theorem}\label{cl:T}Assume \CMD {KEY}.\end{theorem}"
            for suffix in ("", r"\begin{lemma}\label{KEY}A property holds.\end{lemma}"):
                with self.subTest(key=key, suffix=suffix), self.assertRaisesRegex(Problem, key) as e:
                    no_forward_conditions((source + suffix).replace("KEY", key).replace("CMD", cmd))
                self.assertEqual(e.exception.status, 422)


if __name__ == "__main__":
    unittest.main()
