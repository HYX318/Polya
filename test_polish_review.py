"""Round-trip checks for the independent, change-only writing review."""
from copy import deepcopy
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import polish_review
import polishing
from model_config import review_settings
from workspace import Problem


SKILL = """--- math-writing/SKILL.md ---
---
name: math-writing
---
# Personal style

Follow the statement-led style of the paper.
Keep all indispensable derivations.

- Prefer concise prose.
- State which hypothesis is used.
  Explain the purpose of a choice locally.

## Revision workflow

- Make only the requested local edit.
- Compile after each mathematical or typographical patch.
--- math-writing/references/fang-zhao-paper-style.md ---
## Final checklist

- Does every limit specify its topology?
- Does the final PDF show correct formula rendering?
--- math-writing/references/language-expression-corpus.md ---
## Concision

Prefer a concrete subject.

Useful frames:

- \x60A sample sentence.\x60"""


def accepted_review(packet, schema):
    """Construct only the required test fields, with no proposed new text."""
    fields = schema["properties"]["passages"]["items"]["required"]
    rules = schema["properties"]["rules"]["properties"]
    rows = [{field: item["id"] if field == "id" else "ok" for field in fields}
            for item in packet["passages"] if "after" in item]
    return dict(passages=rows, rules={code: spec["enum"][0] for code, spec in rules.items()}, findings=[])


def rejection(packet, schema, before, after, check="inference", pid="p1"):
    reply = accepted_review(packet, schema)
    if check in reply["rules"]:
        reply["rules"][check] = "revise"
    else:
        next(r for r in reply["passages"] if r["id"] == pid)[check] = "revise"
    reply["findings"].append(dict(id=pid, check=check, before=before, after=after,
                                  problem="The connective reverses the implication."))
    return reply


def edit(text, pid="p1"):
    return {"edits": [{"id": pid, "text": text}]}


def target(text, key="a"):
    return dict(id=key, path="main.tex", text=text)


ORIGINAL = r"\begin{proof}It is clear that $P$ is sufficient for $Q$.\end{proof}"
WRONG = r"\begin{proof}Thus $P$ is necessary for $Q$.\end{proof}"
FIXED = r"\begin{proof}Hence $P$ implies $Q$.\end{proof}"


class IndependentReview(unittest.TestCase):
    def pipeline(self, *replies, targets=None, retries=1, preferences="Use short sentences."):
        self.calls = []
        def invoke(role, packet, prompt, schema):
            self.calls.append((role, deepcopy(packet), prompt, schema))
            value = replies[len(self.calls) - 1]
            if isinstance(value, Exception):
                raise value
            return value(packet, schema) if callable(value) else value
        context = dict(files={"main.tex": "Read-only statement"}, preferences=preferences,
                       previous_suggestions=["old comment"], previous_verdict="open")
        return polish_review.run(targets or [target(ORIGINAL)], context, "Keep the last sentence.",
                                 SKILL, invoke, retries=retries)

    def test_review_inherits_the_selected_openai_model_unless_overridden(self):
        with patch.dict(os.environ, {"OPENAI_MODEL": "writer", "OPENAI_REASONING_EFFORT": "high"}, clear=True):
            self.assertEqual(review_settings(), ("writer", "high"))
            os.environ["OPENAI_REVIEW_MODEL"] = " reader "
            self.assertEqual(review_settings(), ("reader", "high"))
            os.environ["OPENAI_REVIEW_REASONING_EFFORT"] = ""
            self.assertEqual(review_settings(), ("reader", None))

    def test_numbering_tracks_the_loaded_source_and_reference_checklist(self):
        rubric = polish_review.checklist(SKILL)
        self.assertEqual(list(rubric.rules), ["S6", "S9", "S10", "S15", "S16", "F3", "F4", "E3"])
        self.assertEqual(rubric.rules["S16"], ("na",))
        self.assertEqual(rubric.rules["F4"], ("na",))
        self.assertNotIn("na", rubric.rules["S15"])
        self.assertIn("Explain the purpose", rubric.text)
        self.assertIn("A sample sentence", rubric.text)
        more = polish_review.checklist(SKILL.replace("concise prose.", "concise prose.\n- A new rule."))
        self.assertEqual(len(more.rules), len(rubric.rules) + 1)
        self.assertIn("[S10] - A new rule.", more.text)
        schema = more.schema()["properties"]["rules"]
        self.assertEqual(schema["required"], list(more.rules))
        self.assertFalse(schema["additionalProperties"])

    def test_independent_review_repairs_semantics_and_cannot_see_prior_verdicts(self):
        edits, receipt = self.pipeline(edit(WRONG), lambda p,s: rejection(p,s,"sufficient","necessary"),
                                       edit(FIXED), accepted_review)
        self.assertEqual([r for r,*_ in self.calls], ["polish", "polish_review"] * 2)
        writer, reviewer, repair, final = self.calls
        self.assertEqual(writer[1]["targets"], repair[1]["targets"])
        self.assertEqual(repair[1]["repair"]["draft"][0]["text"], WRONG)
        self.assertIn("reverses", repair[1]["repair"]["findings"][0]["problem"])
        for received in (reviewer, final):
            packet = received[1]
            self.assertIn("独立", received[2])
            self.assertIn("Read-only statement", received[2])
            self.assertIn("Use short sentences.", received[2])
            self.assertIn("Keep the last sentence.", received[2])
            self.assertEqual(packet["passages"][0]["before"], ORIGINAL)
            self.assertEqual(packet, json.loads(received[2].rsplit("\n", 1)[1]))
            for marker in ["old comment", "previous_verdict", "repair", "retry", "reverses", "edits 字段"]:
                self.assertNotIn(marker, received[2])
        self.assertEqual(reviewer[1]["passages"][0]["after"], WRONG)
        self.assertEqual(final[1]["passages"][0]["after"], FIXED)
        self.assertNotIn("necessary for", final[2])
        self.assertEqual(edits[0]["after"], FIXED)
        self.assertEqual(receipt["calls"], 2)
        self.assertTrue(polish_review.approved(receipt, edits))
        self.assertFalse(polish_review.approved(receipt, [dict(edits[0], after=WRONG)]))
        self.assertFalse(polish_review.approved(receipt, [dict(edits[0], target_id="another")]))
        self.assertFalse(polish_review.approved(None, edits))
        incomplete = deepcopy(receipt)
        del incomplete["rules"]["S10"]
        self.assertFalse(polish_review.approved(incomplete, edits))
        incomplete["rules"]["S10"] = "na"
        self.assertFalse(polish_review.approved(incomplete, edits))
        self.assertNotIn("necessary", json.dumps(receipt))

    def test_every_rule_and_changed_passage_is_required_before_approval(self):
        def broken(change):
            def reply(packet, schema):
                value = accepted_review(packet, schema)
                change(value)
                return value
            return reply
        for name, change in {
            "missing criterion": lambda r:r["passages"][0].pop("scope"),
            "missing passage": lambda r:r["passages"].clear(),
            "unknown id": lambda r:r["passages"][0].update(id="p2"),
            "repeated id": lambda r:r["passages"].append(r["passages"][0]),
            "missing skill clause": lambda r:r["rules"].pop("S10"),
            "invented skill clause": lambda r:r["rules"].update(S99="ok"),
            "required rule skipped": lambda r:r["rules"].update(S15="na"),
            "pretending to compile": lambda r:r["rules"].update(F4="ok"),
            "claim approval without findings": lambda r:r["rules"].update(S10="revise"),
            "claim approval without logic": lambda r:r["passages"][0].update(inference="revise"),
            "reviewer writes prose": lambda r:r.update(edits=[dict(id="p1",text=WRONG)]),
        }.items():
            with self.subTest(test=name), self.assertRaisesRegex(Problem,"完整、可核对"):
                self.pipeline(edit(FIXED),broken(change),broken(change))
            self.assertEqual([c[0] for c in self.calls], ["polish","polish_review","polish_review"])

    def test_dini_inclusion_reversal_has_only_one_repair_note(self):
        folder = Path(__file__).resolve().parent / "examples" / "dini"
        source = (folder / "main.tex").read_text()
        proof = source[source.index(r"\begin{proof}"):source.index(r"\end{proof}") + len(r"\end{proof}")]
        fixed = (folder / "after.tex").read_text().strip()
        wrong = fixed.replace("contains all the", "is contained in all the")
        self.assertNotEqual(wrong, fixed)

        def flag_reversal(packet, schema):
            reply = rejection(packet, schema, "covers the entire space", "is contained in all the")
            reply["findings"][0]["problem"] = "The edit reverses the inclusion."
            for code in ("S9", "S10"):
                reply["rules"][code] = "revise"
                reply["findings"].append(dict(reply["findings"][0], check=code))
            return reply

        edits, receipt = self.pipeline(edit(wrong), flag_reversal, edit(fixed), accepted_review,
                                       targets=[target(proof)])
        note, = self.calls[2][1]["repair"]["findings"]
        self.assertEqual(note["check"], "inference")
        self.assertEqual(note["related_checks"], ["S9", "S10"])
        self.assertNotIn("is contained in all the", self.calls[-1][2])
        self.assertEqual(edits[0]["after"], fixed)
        self.assertTrue(polish_review.approved(receipt, edits))

    def test_unfounded_rejection_never_instructs_the_writer(self):
        for source, draft in [("missing evidence", "necessary"), ("sufficient", "not in new version"),
                              ("$Q$","$Q$"), ("$P$","$Q$")]:
            with self.subTest(a=source,b=draft):
                result, receipt = self.pipeline(edit(WRONG), lambda p,s:rejection(p,s,source,draft),
                                                lambda p,s:rejection(p,s,"sufficient","necessary"),
                                                edit(FIXED),accepted_review)
                self.assertEqual(result[0]["after"],FIXED)
                self.assertEqual(receipt["calls"],3)
                self.assertEqual(self.calls[1], self.calls[2])
                self.assertEqual(self.calls[3][1]["repair"]["findings"][0]["before"],"sufficient")
                self.assertNotIn("missing evidence", self.calls[3][2])

    def test_applicable_skill_failure_is_corrected_then_independently_checked(self):
        verbose = ORIGINAL.replace("It is clear that", "We will now proceed to note that")
        edits, receipt = self.pipeline(edit(verbose),lambda p,s:rejection(p,s,"It is clear that",
                                       "We will now proceed to note that", check="S9"),
                                       edit(FIXED),accepted_review)
        self.assertTrue(polish_review.approved(receipt, edits))
        self.assertEqual(self.calls[2][1]["repair"]["findings"][0]["check"],"S9")
        self.assertNotIn("We will now proceed", self.calls[3][2])

    def test_only_rejected_parts_are_repaired_and_whole_revision_is_rechecked(self):
        targets = [target(ORIGINAL),target("Original argument.", "b"),target("Unchanged lemma.", "c")]
        initial = dict(edits=edit(WRONG)["edits"]+edit("Revised argument.","p2")["edits"])
        fault = lambda p,s:rejection(p,s,"sufficient","necessary")
        result, receipt = self.pipeline(initial,fault,edit(FIXED),accepted_review,targets=targets)
        self.assertEqual([e["after"] for e in result], [FIXED,"Revised argument."])
        self.assertEqual(receipt["passages"],["p1","p2"])
        parts = self.calls[3][1]["passages"]
        self.assertEqual([part["id"] for part in parts],["p1","p2","p3"])
        self.assertEqual(parts[-1]["text"], "Unchanged lemma.")
        self.assertNotIn("after", parts[-1])
        self.assertFalse(polish_review.approved(receipt,result[1:]))
        self.assertFalse(polish_review.approved(receipt,result[::-1]))
        with self.assertRaisesRegex(Problem,"退回的片段"):
            self.pipeline(initial,fault,edit("Unrelated edit.","p2"),targets=targets)
        reduced, receipt = self.pipeline(initial,fault,dict(edits=[]),accepted_review,targets=targets)
        self.assertEqual([e["after"] for e in reduced], ["Revised argument."])
        self.assertEqual(receipt["passages"],["p2"])
        self.assertEqual(self.calls[3][1]["passages"][0]["text"], ORIGINAL)


    def test_review_transport_error_repeat_rejection_and_budget_exhaustion_fail_closed(self):
        fault = lambda p,s:rejection(p,s,"sufficient","necessary")
        with self.assertRaisesRegex(RuntimeError,"offline"):
            self.pipeline(edit(WRONG),RuntimeError("offline"))
        self.assertEqual(len(self.calls),2)
        with self.assertRaisesRegex(Problem,"独立复核"):
            self.pipeline(edit(WRONG),fault,edit(WRONG.replace("Thus","Consequently")),fault)
        self.assertEqual(len(self.calls),4)
        with self.assertRaisesRegex(Problem,"没有解决"):
            self.pipeline(edit(WRONG),fault,edit(WRONG.replace("necessary for","necessary\nfor")))
        self.assertEqual(len(self.calls),3)
        with self.assertRaisesRegex(Problem,"独立复核"):
            self.pipeline(edit(WRONG),fault,retries=0)
        self.assertEqual(len(self.calls),2)

    def test_noop_and_return_to_original_create_no_candidate(self):
        self.assertEqual(self.pipeline(edit(ORIGINAL)),([],None))
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.pipeline(edit(WRONG),lambda p,s:rejection(p,s,"sufficient","necessary"),
                                       dict(edits=[])),([],None))
        self.assertEqual(len(self.calls),3)

    def test_newly_prohibited_forms_and_clear_direction_reversals_are_blocked_first(self):
        for old,new in [
            ("$f$ is increasing.", "$f$ is decreasing."),
            ("$f$ is non-increasing.", "$f$ is non-decreasing."),
            ("函数单调递增。","函数单调递减。"),
            ("Let $x=1$.","We set $x=1$."),
            ("Let $y:=x$.","Set $y:=x$."),
            *(("Hence $A$.","This "+form+" $A$.") for form in ("give","gives","given","giving","gave"))
        ]:
            with self.subTest(after=new), self.assertRaisesRegex(Problem,"原稿未改动"):
                self.pipeline(edit(new),targets=[target(old)],retries=0)
            self.assertEqual(len(self.calls),1)
        for changed in [r"The compact set $K$ is closed.", "The open sets are nested.",
                        r"The citation \cite{given} applies.", "See “This gives the claim.”",
                        r"See \begin{quote}Given such a point.\end{quote}",
                        "See \x60\x60This gives $A$.\x27\x27", r"Use $\text{given}$ here. % given"]:
            with self.subTest(text=changed):
                result,_ = self.pipeline(edit(changed),accepted_review,targets=[target("Now "+changed)])
                self.assertEqual(result[0]["after"], changed)


class ReviewProbe(unittest.TestCase):
    def simulate(self, result, live=True):
        from tests import model_smoke

        def read(role, prompt, schema, **settings):
            self.assertEqual(role, "polish_review")
            self.assertEqual(settings["model"], "reader")
            self.assertFalse(settings["web_search"])
            packet = json.loads(prompt.rsplit("\n", 1)[1])
            self.assertNotIn("repair", packet)
            self.assertNotIn("盲测", prompt)
            if result == "false alarm":
                return rejection(packet, schema, "In order to establish", "To estimate", "clarity", "p2"), None
            if result != "miss" and "is contained in all the" in packet["passages"][0]["after"]:
                check = "clarity" if result == "style only" else "inference"
                return rejection(packet, schema, "covers the entire space", "is contained in all the", check), None
            return accepted_review(packet, schema), None

        with patch.object(model_smoke, "load_project_env"), \
             patch.object(model_smoke, "configured_provider", return_value="openai"), \
             patch.object(model_smoke, "review_settings", return_value=("reader", None)), \
             patch.object(polishing, "load_skill", return_value=SKILL), \
             patch("openai_api.responses_call", side_effect=read) as call, redirect_stdout(StringIO()):
            model_smoke.review_probe(live)
        return call.call_count

    def test_only_real_review_requests_would_be_dispatched(self):
        self.assertEqual(self.simulate("detect", live=False), 0)
        self.assertEqual(self.simulate("detect"), 2)

    def test_probe_detects_missed_reversal_and_false_alarm(self):
        for result, message in [("miss", "放行了包含方向错误"), ("false alarm", "额外退回"),
                                ("style only", "没有定位")]:
            with self.subTest(result=result), self.assertRaisesRegex(RuntimeError, message):
                self.simulate(result)

