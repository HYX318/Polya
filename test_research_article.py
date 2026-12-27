"""Academic manuscript assembly, isolated review and checkpoint recovery."""
import shutil
import unittest
from unittest.mock import patch

from research import graph, manage, paper, report
from test_research import OfflineCase, TARGET, review
from workspace import Problem


class Article(OfflineCase):
    def setUp(self):
        super().setUp()
        self.queue["plan"] = [dict(route="R", decision="prove", reason="Parity.", notation=[], claims=[
            dict(TARGET, depends_on=["Zeta", "Alpha"]),
            dict(TARGET, id="Alpha", kind="lemma", statement="Every multiple of four is even."),
            dict(TARGET, id="Zeta", kind="lemma", statement="If $n$ is even, then $4$ divides $2n$.")])]
        for _ in range(12):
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
                "T": r"By Lemma~\ref{cl:Zeta}, $4$ divides $2n$. The result follows from Lemma~\ref{cl:Alpha}."
            }[packet["claim"]["id"]]
        if role == "write" and packet["part"] == "body":
            result.update(title="Parity of twice an even integer", setting="Let $n$ be an integer.",
                          preliminaries=[dict(kind="definition", label="def:even",
                                              text=r"An integer $m$ is even if $m=2k$ for some $k\in\mathbb Z$."),
                                         dict(kind="assumption", label="hyp:even", text="The integer $n$ is even.")],
                          sections=[dict(title="Divisibility by four", lead="", lemmas=["Zeta", "Alpha"])])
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
        trail = self.requests[self.cut:]
        self.assertEqual([(role, p.get("part")) for role, p, _ in trail[:4]],
                         [("write", "body"), ("paper_review", "body"), ("write", "front"),
                          ("paper_review", "article")])
        self.assertNotIn("claims", trail[2][1])
        for role, p, body in trail:
            if role == "paper_review":
                self.assertNotIn("presentation", p)
                self.assertNotIn("STYLE_SENTINEL", str(p))
                self.assertNotIn("Grouping follows", str(p))
                self.assertIn("presentation", body["text"]["format"]["schema"]["properties"])
        self.assertEqual(final["paper"]["body_digest"], reviewed["paper"]["digest"])
        self.assertEqual(final["paper"]["body_review_call"], reviewed["paper"]["math"]["call"])
        self.assertEqual(report.calls(self.store)[final["paper"]["front_call"]-1]["subject"], "front")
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
            def bad(p, schema):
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
        self.assertNotIn("prove", self.roles()[self.cut:])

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
        self.assertEqual(self.roles()[self.cut:], ["write", "paper_review", "write", "write"])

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
        with patch("research.manage.subprocess.run") as tests:
            tests.return_value.returncode = 0
            manage.upgrade(self.store)
        self.assertEqual(self.state()["delivery"], state["delivery"])
        self.assertEqual(self.store.control()["status"], "awaiting_acceptance")
        manage.accept(self.store, self.store.load()[0])
        with patch("research.manage.subprocess.run") as tests, patch("research.manage.version", return_value="current"), \
                patch.object(self.store, "archive_engine", return_value="current"), \
                patch("research.store.version", return_value="current"):
            tests.return_value.returncode = 0
            manage.upgrade(self.store)
        self.assertEqual(self.store.control()["status"], "accepted")
        self.assertEqual(self.roles(), calls)

