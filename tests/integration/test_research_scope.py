"""Synthetic model drift, from an illustrative TeX equation to a narrower target."""

import json
from copy import deepcopy

from polya.cli import research as cli
from polya.core.errors import Problem
from polya.core.paths import ROOT
from polya.core.storage import digest
from polya.research import graph, manage, paper, report, settings, sources
from polya.research.store import Store

from tests.fixtures.research import BRIEF, TARGET, OfflineCase
from tests.fixtures.scenarios import BASIS, audited, focus, propose

MODEL = "u_t=J*u-u+f(t,x,u)"
AUTONOMOUS = "u_t=J*u-u+f(u)"
QUESTION = "What follows for $" + MODEL + "$?"

TEMPLATE = ROOT / "examples/research/nonlocal-continuity.json"


class ScopeTests(OfflineCase):
    def setUp(self):
        super().setUp()
        self.configure(literature_mode="on_demand")

    def lock(self):
        manage.sync(self.store, proposed=dict(BRIEF, model_tex=MODEL), accept_goal=True)

    def reply(self, role, packet, schema):
        if role == "explore":
            return dict(focus(), question=QUESTION)
        if role == "plan":
            result = propose()
            result["claims"][0]["statement"] = "Given $" + MODEL + "$, " + TARGET["statement"]
            return result
        if role in {"paper_review", "referee"}:
            return audited(packet)
        return super().reply(role, packet, schema)

    def test_template_cli_and_legacy_inputs(self):
        pilot = settings.checked_brief(json.loads(TEMPLATE.read_text()))
        self.assertEqual(pilot["model_tex"], MODEL)
        self.assertIn(r"f(t+\omega,x,u)=f(t,x+L,u)=f(t,x,u)", pilot["definitions"]["PeriodicModel"])
        self.assertIn("任意空间平移", pilot["cases"]["reaction"])
        self.assertIn("自治反例可以否定", str(pilot["constraints"]))
        self.assertIn("反例未涉及", pilot["cases"]["genuine"])
        self.assertEqual(sources.purpose(dict(filename="general.tex", origin="local"), pilot), "model")
        self.assertEqual(settings.checked_brief(dict(BRIEF, model_tex=" ")), BRIEF)
        other = self.base / "cli"
        args = ["init", "--workspace", str(other), "--model-tex", MODEL]
        with self.assertRaisesRegex(Problem, "--brief"):
            cli.execute(cli.parser().parse_args(args + ["--brief", str(TEMPLATE)]))
        cli.execute(cli.parser().parse_args(args + ["--topic", "Synthetic", "--goal", QUESTION]))
        with Store(other) as store:
            self.assertEqual(store.brief()["model_tex"], MODEL)
            self.assertEqual(store.load()[1]["brief"], store.brief())
        self.post.assert_not_called()

    def test_math_only_and_consistent_author_locks(self):
        for formula in (None, "$x$", "x\ny", r"\input{a}", r"\[x\]", r"\begin{align}x\end{align}", "x" * 501):
            with self.subTest(formula=formula), self.assertRaises(Problem):
                settings.checked_brief(dict(BRIEF, model_tex=formula))
        for statement in (
            MODEL,
            "For $" + AUTONOMOUS + "$. % " + QUESTION,
            r"\begin{verbatim}" + QUESTION + r"\end{verbatim}",
        ):
            with self.assertRaisesRegex(Problem, "主模型"):
                settings.checked_brief(dict(BRIEF, model_tex=MODEL, target_tex=statement))
        for statement in (QUESTION, r"\(" + MODEL + r"\)", r"\[" + MODEL + r"\]"):
            settings.checked_brief(dict(BRIEF, model_tex=MODEL, target_tex=statement))

    def test_tex_text_and_control_word_fragments_are_not_math_occurrences(self):
        for statement in (
            r"$\inf(t,x,u)$",
            r"$f(u)\text{compare f(t,x,u)}$",
            r"\[f(u)\textup {compare {f(t,x,u)}}\]",
            r"\[f(u)\intertext{f(t,x,u)}\]",
        ):
            with self.subTest(statement=statement), self.assertRaisesRegex(Problem, "主模型"):
                settings.require_model({"model_tex": "f(t,x,u)"}, statement)
        with self.assertRaisesRegex(Problem, "主模型"):
            settings.require_model({"model_tex": r"\in"}, r"$\infty$")
        settings.require_model({"model_tex": MODEL}, r"\[\text{for }" + MODEL + r"\]")

    def test_model_example_cannot_replace_question_after_lookup(self):
        self.lock()
        path = self.base / "example.tex"
        path.write_text("\\section{Example}\\label{sec:example}\n$" + AUTONOMOUS + "$.")
        original = path.read_bytes()
        manage.add_source(self.store, "Example", filename=path, allow_api=True, purpose="model")
        self.queue["explore"] = [
            dict(focus("Example", "sec:example", "context"), question=QUESTION),
            dict(focus(), question=QUESTION.replace(MODEL, AUTONOMOUS)),
        ]
        s = self.run_job(steps=4)
        self.assertEqual(self.roles(), ["explore", "explore"])
        self.assertEqual(s["stage"], "explore")
        self.assertEqual(s["exploration"]["question"], QUESTION)
        self.assertIn("主模型", s["failures"][-1]["reason"])
        packet = self.requests[1][1]["problem"]
        self.assertIn(AUTONOMOUS, str(packet["model_context"]))
        self.assertEqual(packet["model_tex"], MODEL)
        self.assertEqual(self.run_job(steps=1)["stage"], "plan")
        self.assertIn("主模型", str(self.requests[-1][1]["local_checks"]))
        self.assertEqual(path.read_bytes(), original)

    def test_drift_in_plan_is_bounded_before_proof_or_citation_checks(self):
        self.lock()
        self.configure(max_revisions=0)
        narrowed = propose()
        narrowed["claims"][0]["statement"] = "For $" + AUTONOMOUS + "$, consider the periodic wave."
        self.queue["plan"] = [narrowed]
        s = self.run_job("partial")
        self.assertEqual(self.roles(), ["explore", "plan"])
        self.assertFalse(s["claims"])
        self.assertIn("主模型", s["open"][-1]["reason"])

    def test_explicit_change_does_not_reuse_old_work_or_reset_usage(self):
        self.lock()
        self.add()
        s = self.run_job()
        paper.verify_paper(s)
        self.assertEqual(s["stage"], "compile")
        for role, packet, body in self.requests:
            if role in {"explore", "plan", "prove", "referee", "write", "paper_review"}:
                self.assertEqual(packet["problem"]["model_tex"], MODEL)
            if role in {"referee", "paper_review"}:
                self.assertIn("model_check", body["text"]["format"]["schema"]["required"])
                self.assertNotIn(BASIS, str(packet))
        text = report.markdown(s, report.status(self.store))
        self.assertIn("作者指定的主模型", text)
        self.assertIn(BASIS, text)
        rev = self.store.load()[0]
        history = report.calls(self.store)
        with self.assertRaisesRegex(Problem, "主模型"):
            manage.amend(self.store, rev, "T", TARGET["statement"])
        for proposed in (BRIEF, dict(BRIEF, model_tex=AUTONOMOUS)):
            with self.assertRaisesRegex(Problem, "accept-goal-change"):
                manage.sync(self.store, proposed=proposed)
        self.assertEqual(self.store.load()[0], rev)
        manage.sync(self.store, proposed=BRIEF, accept_goal=True)
        new = self.state()
        self.assertFalse(new["claims"] or new["reviews"] or new["paper"])
        self.assertEqual(new["goal_status"], "conjecture")
        self.assertEqual(new["sources"], s["sources"])
        self.assertEqual(self.store.load(rev)[1], s)
        self.assertEqual(report.calls(self.store), history)
        with self.assertRaisesRegex(Problem, "accept-goal-change"):
            manage.sync(self.store, proposed=dict(BRIEF, model_tex=MODEL))

    def test_formula_in_abstract_and_proof_does_not_cover_changed_theorem(self):
        self.lock()
        s = self.run_job()
        tex, _ = paper.read_draft(self.store, s)
        altered = tex.replace(MODEL, AUTONOMOUS).replace(r"\begin{abstract}", r"\begin{abstract}" + QUESTION)
        altered = altered.replace(r"\begin{proof}", r"\begin{proof}" + QUESTION)
        with self.assertRaisesRegex(Problem, "主模型"):
            paper.check_document(s, altered)

    def test_autonomous_counterexample_can_refute_general_claim_leaving_genuine_open(self):
        pilot = settings.checked_brief(json.loads(TEMPLATE.read_text()))
        cases = pilot["cases"]
        manage.sync(self.store, proposed=dict(pilot, missing=[]), accept_goal=True)
        plan = propose()
        plan["claims"][0].update(
            statement="For every $" + MODEL + "$, the test property holds.", inputs=["PeriodicModel"], cases=list(cases)
        )
        self.queue["plan"] = [plan]
        self.queue["prove"] = [
            dict(outcome="counterexample", derivation="Synthetic autonomous witness at zero.", issue="", source_map=[])
        ]
        self.queue["referee"] = [
            lambda p, _: dict(
                audited(p),
                cases=[
                    dict(
                        id=k,
                        assessment="covered" if k in {"reaction", "kernel", "zero"} else "outside_counterexample",
                        reason="The synthetic witness is autonomous at zero speed.",
                    )
                    for k in cases
                ],
            )
        ]
        s = self.run_job("refuted")
        graph.verify_refutation(s)
        self.assertEqual({r["id"] for r in s["open"] if "id" in r}, {"genuine", "rational", "irrational"})
        self.assertIn("genuine", report.status(self.store)["reason"])
        self.assertIn("genuine 仍待判定", report.markdown(s, report.status(self.store)))
        self.assertNotIn("write", self.roles())
        self.assertFalse(s["paper"] or s["delivery"])

    def test_lemma_only_verdict_cannot_refute_general_target_despite_matching_formula(self):
        self.lock()
        self.queue["prove"] = [
            dict(outcome="counterexample", derivation="Take an autonomous example.", issue="", source_map=[])
        ]
        self.queue["referee"] = [lambda packet, schema: audited(packet, "supporting_only")]
        s = self.run_job(steps=5)
        self.assertEqual(s["stage"], "prove")
        self.assertNotEqual(s["goal_status"], "refuted")
        self.assertIn("主模型", s["reviews"][-1]["blocked"])
        self.assertNotIn("receipt", s["claims"]["T"])
        self.assertEqual(self.roles().count("referee"), 1)

    def test_full_review_cannot_clear_model_mismatch(self):
        self.lock()
        self.queue["paper_review"] = [lambda packet, schema: audited(packet, "mismatch")]
        s = self.run_job(steps=8)
        self.assertEqual(s["stage"], "prove")
        self.assertIn(BASIS, s["failures"][-1]["reason"])
        self.assertNotIn("polish", self.roles())
        self.assertFalse(s.get("delivery"))

    def test_scope_objection_goes_to_author_then_fresh_referee(self):
        self.lock()
        self.queue["prove"] = [
            dict(outcome="proof", derivation="Use arbitrary spatial translations.", issue="", source_map=[])
        ]
        self.queue["referee"] = [lambda p, _: audited(p, "mismatch")]
        s = self.run_job(steps=5)
        self.assertEqual(s["stage"], "prove")
        self.assertNotIn("receipt", s["claims"]["T"])
        self.assertNotIn("abandoned", s)
        s = self.run_job(steps=2)
        self.assertEqual(self.roles()[-2:], ["prove", "referee"])
        self.assertIn(BASIS, str(self.requests[-2][1]["revisions"]))
        self.assertNotIn(BASIS, str(self.requests[-1][1]))
        self.assertNotIn("arbitrary spatial translations", str(self.requests[-1][1]))
        graph.verify_claims(s)

    def test_revalidation_needs_explicit_scope_basis_even_with_valid_digest(self):
        self.lock()
        s = self.run_job()
        for value in ("unclear", "supporting_only", "mismatch"):
            receipt = deepcopy(s["paper"]["math"])
            receipt["audit"]["model_check"]["result"] = value
            receipt["binding"] = paper.review_binding(s, receipt["audit"])
            s["paper"]["math"] = receipt
            with self.assertRaisesRegex(Problem, "全文"):
                paper.verify_paper(s)
        self.assertTrue(
            graph.covers_model(s, audited({"inspect_ids": [], "source_ids": []}, "supporting_only"), lemma=True)
        )
        c = s["claims"]["T"]
        receipt = c["receipt"]
        receipt["audit"]["model_check"]["basis"] = " "
        receipt["digest"] = digest([graph.bindings(s, c), receipt["audit"]])
        with self.assertRaisesRegex(Problem, "核查"):
            graph.verify_claims(s)
