"""Academic manuscript assembly, isolated review and checkpoint recovery."""

import shutil
import unittest
from copy import deepcopy
from unittest.mock import patch

from polya.core.errors import Problem
from polya.research import graph, manage, paper, report

from tests.fixtures.research import TARGET, OfflineCase, review


class ManuscriptReferences(OfflineCase):
    def setUp(self):
        super().setUp()
        self.queue["plan"] = [
            dict(
                route="R",
                decision="prove",
                reason="Two branches, one with a nested estimate.",
                notation=[],
                claims=[
                    dict(TARGET, depends_on=["M", "B"]),
                    dict(TARGET, id="M", kind="lemma", depends_on=["L"]),
                    dict(TARGET, id="L", kind="lemma", depends_on=["Base"]),
                    dict(TARGET, id="Base", kind="lemma"),
                    dict(TARGET, id="B", kind="lemma"),
                ],
            )
        ]
        self.configure(stage_budgets={"write": {"max_calls": 0}})
        self.before = self.run_job()
        self.assertEqual(self.before["stage"], "write")
        self.configure(stage_budgets={})
        self.cut = len(self.requests)

    def cross_references(self, packet, schema):
        draft = self.reply("write", packet, schema)
        items = {item["id"]: item for item in draft["claims"]}
        items["T"]["proof"] += (
            r" \emph{The estimate.} Apply Lemma~\ref{cl:L} with the bound of Lemma~\ref{cl:Base}."
            r" The same bound in Lemma~\ref{cl:Base} applies again."
        )
        items["M"]["proof"] += r" See also Lemma~\ref{cl:Base}."
        return draft

    def test_presentation_repair_can_cite_reviewed_ancestors_without_changing_proof_receipts(self):
        def objection(packet, _):
            audit = review(packet)
            audit["presentation"]["issues"] = [dict(location="Main proof", repair="Use the earlier estimate directly.")]
            return audit

        self.queue["paper_review"] = [objection]
        self.run_job(steps=2)
        self.queue["write"] = [self.cross_references]
        revised = self.run_job(steps=1)
        self.assertEqual(revised["stage"], "paper_review")
        self.assertEqual(revised["claims"], self.before["claims"])
        self.assertEqual(revised["prior_reviews"], self.before["prior_reviews"])
        final = self.run_job()
        self.assertEqual(final["stage"], "compile")
        paper.verify_paper(final)
        self.assertEqual(self.roles()[self.cut :].count("prove"), 0)
        for role, packet, body in self.requests[self.cut :]:
            if role == "paper_review" or (role == "write" and packet["part"] == "body"):
                refs = packet["claim_references"]
                self.assertEqual(refs["T"], {"required": ["B", "M"], "optional": ["Base", "L"]})
                self.assertEqual(refs["M"], {"required": ["L"], "optional": ["Base"]})
                self.assertEqual(refs["B"], {"required": [], "optional": []})
                self.assertIn("claim_references", body["input"].rsplit("\n", 1)[0])

    def test_missing_direct_or_out_of_branch_references_are_still_blocked(self):
        self.run_job(steps=1)
        packet = self.requests[-1][1]
        for key, ref, issue in [
            ("T", "L", "M"),
            ("M", "B", "B"),
            ("M", "T", "T"),
            ("B", "B", "B"),
            ("T", "Unknown", "Unknown"),
        ]:
            with self.subTest(key=key, ref=ref):
                draft = self.reply("write", packet, None)
                item = next(c for c in draft["claims"] if c["id"] == key)
                if key == "T" and ref == "L":
                    item["proof"] = item["proof"].replace("cl:M", "cl:L")
                else:
                    item["proof"] += r" See \ref{cl:" + ref + "}."
                with self.assertRaises(Problem) as failure:
                    paper.assemble(self.before, draft)
                self.assertIn(key, str(failure.exception))
                self.assertIn(issue, str(failure.exception))

    def test_original_proof_must_still_match_declared_edges_exactly(self):
        state = deepcopy(self.before)
        claim = state["claims"]["T"]
        trial = dict(claim["candidate"])
        trial["derivation"] += r" See \ref{cl:Base}."
        with self.assertRaisesRegex(Problem, "候选证明"):
            graph.candidate(state, claim, trial)

    def test_local_error_preserves_the_requested_edit_and_reports_the_invalid_link(self):
        def objection(packet, _):
            audit = review(packet)
            audit["presentation"]["issues"] = [dict(location="Main proof", repair="Reuse the estimate from L.")]
            return audit

        def invalid_link(packet, schema):
            result = self.cross_references(packet, schema)
            next(item for item in result["claims"] if item["id"] == "M")["proof"] += r" See \ref{cl:B}."
            return result

        self.queue["paper_review"] = [objection]
        self.run_job(steps=2)
        self.queue["write"] = [invalid_link, self.cross_references]
        revised = self.run_job(steps=2)
        self.assertEqual(revised["stage"], "paper_review")
        repair = self.requests[-1][1]["revision"]
        self.assertIn("Reuse the estimate from L.", str(repair["presentation"]))
        self.assertIn("M 引用了依赖链以外的命题 B", repair["problem"])
        self.assertNotIn("paper_feedback", revised)

    def test_retry_from_old_checkpoint_explains_that_the_ancestor_is_allowed(self):
        self.run_job(steps=1)
        previous = self.cross_references(self.requests[-1][1], None)
        state = deepcopy(self.before)
        state["paper_feedback"] = dict(problem="稿件实际命题引用与证明依赖图不一致。", previous=previous)
        old = self.store.checkpoint(state, "old manuscript rejection", status="paused")
        self.queue["write"] = [self.cross_references]
        self.assertEqual(self.run_job(steps=1)["stage"], "paper_review")
        feedback = self.requests[-1][1]["revision"]
        self.assertIn("符合当前规则", feedback["problem"])
        self.assertEqual(feedback["previous"], previous)
        self.assertEqual(self.store.load(old)[1], state)


class Article(OfflineCase):
    def setUp(self):
        super().setUp()
        self.queue["plan"] = [
            dict(
                route="R",
                decision="prove",
                reason="Parity.",
                notation=[],
                claims=[
                    dict(TARGET, depends_on=["Zeta", "Alpha"]),
                    dict(TARGET, id="Alpha", kind="lemma", statement="Every multiple of four is even."),
                    dict(TARGET, id="Zeta", kind="lemma", statement="If $n$ is even, then $4$ divides $2n$."),
                ],
            )
        ]
        for _ in range(16):
            if self.run_job(steps=1)["stage"] == "write":
                break
        self.assertEqual(self.state()["stage"], "write")
        self.cut = len(self.requests)
        self.claims = self.state()["claims"]

    def reply(self, role, packet, schema):
        result = super().reply(role, packet, schema)
        if role == "prove":
            result["derivation"] = {
                "Alpha": r"If $m=4k$ with $k\in\mathbb Z$, then $m=2(2k)$.",
                "Zeta": r"Write $n=2k$ with $k\in\mathbb Z$. Then $2n=4k$.",
                "T": r"By Lemma~\ref{cl:Zeta}, $4$ divides $2n$. The result follows from Lemma~\ref{cl:Alpha}.",
            }[packet["claim"]["id"]]
        if role == "write" and packet["part"] == "body":
            result.update(
                title="Parity of twice an even integer",
                setting="Let $n$ be an integer.",
                preliminaries=[
                    dict(
                        kind="definition",
                        label="def:even",
                        text=r"An integer $m$ is even if $m=2k$ for some $k\in\mathbb Z$.",
                    ),
                    dict(kind="assumption", label="hyp:even", text="The integer $n$ is even."),
                ],
                sections=[dict(title="Divisibility by four", lead="", lemmas=["Zeta", "Alpha"])],
            )
        return result

    def test_body_is_readable_before_front_matter_and_billing_survives_resume(self):
        body = self.run_job(steps=1)
        self.assertEqual(body["paper"]["part"], "body")
        raw, _ = paper.read_draft(self.store, body)
        self.assertNotIn("abstract", raw)
        self.assertNotIn("Introduction", raw)
        self.assertIn(r"\begin{definition}\label{def:even}", raw)
        self.assertIn(r"\begin{assumption}\label{hyp:even}", raw)
        self.assertLess(raw.index(r"\label{cl:Zeta}"), raw.index(r"\label{cl:Alpha}"))
        self.assertLess(raw.index(r"\section{Divisibility by four}"), raw.index(r"\section{Proof of Theorem"))
        self.assertIn("数学正文候选稿", report.markdown(body, report.status(self.store)))
        self.assertEqual(self.state()["stage"], "paper_review")
        with self.assertRaises(Problem):
            paper.complete(body, raw, {})
        reviewed = self.run_job(steps=1)
        self.assertEqual(reviewed["stage"], "write")
        paper.verify_paper(reviewed)
        rev = self.store.load()[0]
        calls = report.calls(self.store)
        self.configure(stage_budgets={"write": {"max_calls": 1}})
        self.run_job()
        self.assertEqual(self.store.load()[0], rev)
        self.assertEqual(report.calls(self.store), calls)
        self.configure(stage_budgets={})
        full = self.run_job(steps=1)
        self.assertEqual(full["stage"], "paper_review")
        self.assertEqual(full["paper"]["part"], "article")
        self.assertNotIn("math", full["paper"])
        composed, _ = paper.read_draft(self.store, full)
        self.assertIn(r"\section{Introduction}", composed)
        self.assertEqual(composed.split(r"\section{Notation")[1], raw.split(r"\section{Notation")[1])
        self.assertEqual(self.store.load(rev)[1], reviewed)
        with self.assertRaises(Problem):
            paper.verify_paper(full)
        final = self.run_job()
        self.assertEqual(final["stage"], "compile")
        paper.verify_paper(final)
        self.assertEqual(final["claims"], self.claims)
        trail = self.requests[self.cut :]
        self.assertEqual(
            [(role, p.get("part")) for role, p, _ in trail[:4]],
            [("write", "body"), ("paper_review", "body"), ("write", "front"), ("paper_review", "article")],
        )
        self.assertNotIn("claims", trail[2][1])
        for role, p, body in trail:
            if role == "paper_review":
                self.assertNotIn("presentation", p)
                self.assertNotIn("STYLE_SENTINEL", str(p))
                self.assertNotIn("Grouping follows", str(p))
                self.assertIn("presentation", body["text"]["format"]["schema"]["properties"])
        self.assertEqual(final["paper"]["body_digest"], reviewed["paper"]["digest"])
        self.assertEqual(final["paper"]["body_review_call"], reviewed["paper"]["math"]["call"])
        self.assertEqual(report.calls(self.store)[final["paper"]["front_call"] - 1]["subject"], "front")
        md = report.markdown(final, report.status(self.store))
        self.assertIn("数学正文写作审查", md)
        self.assertIn("整稿写作审查", md)
        for key in ("front_call", "body_review_call"):
            with self.subTest(call=key):
                cid = final["paper"][key]
                with self.store.db:
                    old = self.store.db.execute("SELECT result FROM calls WHERE id=?", (cid,)).fetchone()[0]
                    self.store.db.execute("UPDATE calls SET result='{}' WHERE id=?", (cid,))
                    with self.assertRaises(Problem):
                        self.store.verify(final)
                    self.store.db.execute("UPDATE calls SET result=? WHERE id=?", (old, cid))

    def test_reject_bad_headings_chinese_and_late_conditions_before_review(self):
        for error, marker in (("narrative", "标题"), ("late", "前引"), ("mixed", "中文")):

            def bad(p, schema, error=error):
                result = self.reply("write", p, schema)
                if error == "narrative":
                    result["sections"][0]["title"] = "How we solved the problem"
                if error == "late":
                    target = next(c for c in result["claims"] if c["id"] == "T")
                    target["statement"] += r" Assume \eqref{eq:late}."
                    result["claims"][0]["proof"] += r"\begin{equation}\label{eq:late}1=1\end{equation}"
                if error == "mixed":
                    result["setting"] += " $考虑非线性项$"
                return result

            self.configure(max_revisions=5)
            self.queue["write"] = [bad]
            failed = self.run_job(steps=1)
            self.assertIn(marker, failed["failures"][-1]["reason"])
            self.assertIsNone(failed["paper"])
            self.assertEqual(failed["claims"], self.claims)
            self.assertNotIn("paper_review", self.roles())

    def test_structure_objection_does_not_invalidate_proofs_or_allow_another_vote(self):
        def objection(p, _):
            record = review(p)
            record["presentation"]["issues"] = [dict(location="Lemma 2", repair="WRITING_FIX")]
            return record

        self.queue["paper_review"] = [objection]
        rejected = self.run_job(steps=2)
        self.assertIn("WRITING_FIX", str(rejected["paper_feedback"]))
        self.assertEqual(rejected["stage"], "write")
        graph.verify_claims(rejected)
        self.assertNotIn("math", rejected["paper"])
        self.run_job(steps=1)
        self.assertEqual(self.roles().count("paper_review"), 1)
        self.assertIn("WRITING_FIX", str(self.requests[-1][1]))

        def revised(p, schema):
            result = self.reply("write", p, schema)
            result["sections"][0]["title"] = "Divisibility of even integers"
            return result

        self.queue["write"] = [revised]
        state = self.run_job()
        self.assertEqual(state["stage"], "compile")
        self.assertEqual(state["claims"], self.claims)
        self.assertTrue(all("WRITING_FIX" not in str(p) for role, p, _ in self.requests if role == "paper_review"))
        self.assertNotIn("prove", self.roles()[self.cut :])

    def test_mathematical_gap_takes_precedence_over_writing(self):
        def gap(p, _):
            audit = review(p, kind="gap", key="Zeta")
            audit["presentation"]["issues"] = [dict(location="Lemma", repair="Shorten")]
            return audit

        self.queue["paper_review"] = [gap]
        state = self.run_job(steps=2)
        self.assertEqual(state["stage"], "prove")
        self.assertEqual(state["claims"]["Zeta"]["status"], "gap")
        self.assertNotIn("receipt", state["claims"]["T"])
        self.assertEqual(state["claims"]["Alpha"], self.claims["Alpha"])
        self.assertIsNone(state["paper"])

    def test_invalid_introduction_does_not_rewrite_or_rereview_the_body(self):
        current = self.run_job(steps=2)
        self.queue["write"] = [dict(abstract="An example.", introduction=r"By \cite{invented}.")]
        failed = self.run_job(steps=1)
        self.assertEqual(failed["paper"], current["paper"])
        self.assertIn("引用", failed["failures"][-1]["reason"])
        state = self.run_job(steps=1)
        self.assertEqual(state["stage"], "paper_review")
        self.assertEqual(self.roles()[self.cut :], ["write", "paper_review", "write", "write"])

    def upgrade_template(self, stage, steps):
        with patch.object(paper, "PREAMBLE", paper.LEGACY_PREAMBLE):
            old = self.run_job(steps=steps)
        self.assertEqual(old["stage"], stage)
        old["engine"] = "old-template"
        rev = self.store.checkpoint(old, "old template", status="paused")
        calls = report.calls(self.store)
        previous, bib = paper.read_draft(self.store, old)
        self.assertTrue(previous.startswith(paper.LEGACY_PREAMBLE))
        with patch("polya.research.manage.subprocess.run") as tests:
            tests.return_value.returncode = 0
            manage.upgrade(self.store)
        updated = self.state()
        self.store.verify(updated)
        self.assertEqual(self.store.control()["status"], "paused")
        self.assertEqual(report.calls(self.store), calls)
        self.assertEqual(self.store.load(rev)[1], old)
        self.assertEqual(paper.read_draft(self.store, old), (previous, bib))
        self.assertEqual(updated["claims"], old["claims"])
        self.assertEqual(updated["reviews"], old["reviews"])
        self.assertEqual(updated["retries"], old["retries"])
        return old, updated, previous, bib

    def test_timeout_at_body_review_reuses_the_writer_result_after_template_upgrade(self):
        old, state, tex, bib = self.upgrade_template("paper_review", 1)
        self.assertEqual(state["stage"], "paper_review")
        self.assertEqual(state["paper"]["template_parent"], old["paper"]["digest"])
        self.assertEqual(state["paper"]["author_call"], old["paper"]["author_call"])
        expected = paper.PREAMBLE + tex[len(paper.LEGACY_PREAMBLE) :]
        self.assertEqual(paper.read_draft(self.store, state), (expected, bib))
        self.assertNotIn("math", state["paper"])
        reviewed = self.run_job(steps=1)
        self.assertEqual(self.roles()[self.cut :], ["write", "paper_review"])
        self.assertEqual(self.requests[-1][1]["manuscript"], expected)
        paper.verify_paper(reviewed)

    def test_upgrade_of_reviewed_body_keeps_review_and_retemplates_at_composition(self):
        old, state, tex, _ = self.upgrade_template("write", 2)
        self.assertEqual(state["paper"], old["paper"])
        paper.verify_paper(state)
        full = self.run_job(steps=1)
        updated, _ = paper.read_draft(self.store, full)
        self.assertTrue(updated.startswith(paper.PREAMBLE))
        self.assertTrue(updated.endswith(tex.split(r"\maketitle", 1)[1]))
        self.assertEqual(full["paper"]["body_digest"], old["paper"]["digest"])
        self.assertEqual(self.roles()[self.cut :], ["write", "paper_review", "write"])
        self.assertEqual(full["stage"], "paper_review")
        self.assertNotIn("math", full["paper"])

    def test_retemplating_a_polished_file_never_transfers_a_verdict_to_new_bytes(self):
        old, state, tex, bib = self.upgrade_template("compile", None)
        self.assertEqual(state["paper"]["kind"], "draft")
        self.assertEqual(state["stage"], "paper_review")
        self.assertEqual(paper.read_draft(self.store, state), (paper.current_template(tex), bib))
        for name in ("math", "polishing", "polish_binding", "parent"):
            self.assertIn(name, old["paper"])
            self.assertNotIn(name, state["paper"])
        with self.assertRaises(Problem):
            paper.verify_paper(state)
        self.assertEqual(self.run_job(steps=1)["stage"], "polish")

    @unittest.skipUnless(all(shutil.which(t) for t in ("pdflatex", "pdftoppm", "pdftotext")), "TeX and Poppler")
    def test_structured_document_compiles_and_upgrade_preserves_delivery(self):
        self.config["tools"]["compile"] = True
        self.configure()
        state = self.run_job("awaiting_acceptance")
        final = self.home / state["delivery"]["base"]
        self.assertTrue((final / "main.pdf").read_bytes().startswith(b"%PDF-"))
        self.assertFalse(state["build"]["errors"])
        calls = self.roles()
        state["engine"] = "earlier"
        self.store.checkpoint(state, "legacy", status="awaiting_acceptance")
        with patch("polya.research.manage.subprocess.run") as tests:
            tests.return_value.returncode = 0
            manage.upgrade(self.store)
        self.assertEqual(self.state()["delivery"], state["delivery"])
        self.assertEqual(self.store.control()["status"], "awaiting_acceptance")
        manage.accept(self.store, self.store.load()[0])
        with (
            patch("polya.research.manage.subprocess.run") as tests,
            patch("polya.research.manage.version", return_value="current"),
            patch.object(self.store, "archive_engine", return_value="current"),
            patch("polya.research.store.version", return_value="current"),
        ):
            tests.return_value.returncode = 0
            manage.upgrade(self.store)
        self.assertEqual(self.store.control()["status"], "accepted")
        self.assertEqual(self.roles(), calls)
