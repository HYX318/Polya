"""Undated manuscripts and migration of checkpointed evidence. All data are synthetic."""

import subprocess
from copy import deepcopy
from unittest.mock import patch

from polya.core.errors import Problem
from polya.research import graph, literature, manage, report, sources, workflow

from tests.fixtures.research import FACT, OfflineCase
from tests.fixtures.scenarios import reading

HEADER = r"""\documentclass{article}
\title{Synthetic Note}
\author{A. Example}
\author{B. Author}
\date{}
\begin{document}
\maketitle
"""
BODY = "Lemma 1. " + FACT["quote"]
AUTHORS = ["A. Example", "B. Author"]
FIRST = dict(FACT, page="text:1")


class UndatedManuscript(OfflineCase):
    def setUp(self):
        super().setUp()
        self.source_file = self.base / "private.tex"
        self.source_file.write_text(HEADER + BODY)
        self.bib = reading(authors=AUTHORS, year="", version="")["bibliography"]

    def register(self):
        manage.add_source(self.store, None, filename=self.source_file, allow_api=True)
        self.queue["literature"] = [dict(summary="AUTHOR_SENTINEL", evidence=[FIRST], bibliography=self.bib)]

    def test_undated_copy_requires_review_and_replacement_invalidates_identity(self):
        self.register()
        pending = self.run_job(steps=2)
        candidate = pending["literature"][0]["bibliography"]
        doc = pending["sources"]["Local1"]
        self.assertNotIn("kind", doc)
        self.assertEqual(candidate["fields"]["kind"], "local_manuscript")
        self.assertFalse(sources.complete_metadata(dict(doc, **candidate["fields"])))
        self.assertFalse(literature.verified(pending))
        with self.assertRaises(Problem):
            graph.usable(pending, "E1")
        s = self.run_job(steps=2)
        self.assertEqual(self.roles(), ["literature", "source_review"])
        source = s["sources"]["Local1"]
        receipt = source["metadata_receipt"]
        self.assertEqual(source["year"], "")
        self.assertEqual(source["authors"], " and ".join(AUTHORS))
        self.assertEqual(receipt["original_sha256"], doc["files"][doc["original"]])
        self.assertEqual(source["version"], "Local copy SHA-256 " + receipt["original_sha256"][:16])
        self.assertEqual(graph.usable(s, "E1")["status"], "verified")
        _, packet, request = self.requests[-1]
        self.assertEqual(packet["evidence"]["source"]["kind"], "local_manuscript")
        for secret in ("private.tex", "metadata_receipt", "AUTHOR_SENTINEL", "reading_call"):
            self.assertNotIn(secret, request["input"])
        bad = deepcopy(source)
        bad["metadata_receipt"]["original_sha256"] = "0" * 64
        self.assertFalse(sources.complete_metadata(bad))
        manage.add_source(self.store, "Local1", replace=True, allow_api=False)
        kept = self.state()["sources"]["Local1"]
        self.assertEqual(kept["kind"], "local_manuscript")
        self.assertEqual(kept["metadata_receipt"], receipt)
        self.assertFalse(sources.readable(kept))
        self.source_file.write_text(HEADER.replace("Synthetic Note", "New Note") + BODY)
        manage.add_source(self.store, "Local1", replace=True, filename=self.source_file)
        changed = self.state()["sources"]["Local1"]
        self.assertNotIn("kind", changed)
        self.assertNotIn("metadata_receipt", changed)
        self.assertFalse(any(changed[k] for k in ("title", "authors", "version", "year")))

    def test_missing_year_does_not_waive_source_or_authorship_checks(self):
        self.register()
        source = self.state()["sources"]["Local1"]

        def proposal(doc=source, text=HEADER, **values):
            return literature.propose_bibliography(doc, {"text:1": text + BODY}, dict(self.bib, **values), 1)

        for fields in (
            dict(origin="arxiv"),
            dict(url="https://example.org/notes"),
            dict(doi="10.1234/abc"),
            dict(original="note.pdf", files={"note.pdf": "0" * 64}),
            dict(version="Crossref metadata"),
        ):
            with self.subTest(fields=fields):
                self.assertIn("error", proposal(doc=dict(source, **fields)))
        for fields in (
            dict(title="Synthetic"),
            dict(authors=AUTHORS[:1]),
            dict(authors=AUTHORS[::-1]),
            dict(authors=[]),
            dict(year="2026"),
            dict(title=""),
            dict(version="published"),
        ):
            with self.subTest(fields=fields):
                self.assertIn("error", proposal(**fields))
        for header in (
            HEADER.replace(r"\author{B", r"%\author{B"),
            HEADER.replace(r"\date{}", r"\date{2020}"),
            HEADER.replace(r"\date{}", r"\journal{Test}"),
            HEADER.replace(r"\title", r"%\title"),
            HEADER.replace(r"\title", r"\title{Another}\title"),
        ):
            with self.subTest(header=header):
                self.assertIn("error", proposal(text=header))
        self.assertEqual(
            proposal(text=HEADER.replace("}\n\\author{B", r" \and B"))["fields"]["kind"], "local_manuscript"
        )

    def test_review_disagreement_never_promotes_manuscript(self):
        self.register()
        self.queue["source_review"] = [lambda p, s: dict(self.reply("source_review", p, s), identity="uncertain")]
        state = self.run_job(steps=4)
        self.assertEqual(state["evidence"]["E1"]["status"], "disputed")
        self.assertNotIn("metadata_receipt", state["sources"]["Local1"])
        self.assertFalse(literature.verified(state))

    def legacy(self):
        # Split across two separately billed reading packets, with a failed
        # locator, a genuine reviewer objection and an unrelated dispute.
        self.source_file.write_text(HEADER + BODY + "\f" + "x" * (sources.PAGE_LIMIT - len(BODY) - 1) + "\n" + BODY)
        self.register()
        queue = self.queue["literature"]
        queue[0]["evidence"] = [FIRST, FIRST, dict(FIRST, quote="Not found in the document."), FIRST]
        queue.append(dict(summary="second reading", evidence=[FACT, FACT]))
        old = dict(reading_call=1, error="未能从原文确认完整题名、作者和年份。")
        with patch("polya.research.literature.propose_bibliography", return_value=old):
            state = self.run_job(steps=8)
        self.assertEqual(self.roles(), ["literature", "literature"])
        self.assertEqual(state["stage"], "source_review")
        self.assertEqual(state["evidence"]["E5"]["status"], "disputed")
        self.assertEqual(state["evidence"]["E6"]["status"], "unverified")
        state["evidence"]["E2"].update(review_call=99, review={"identity": "uncertain"})
        state["evidence"]["E4"]["reason"] = "Another objection"
        state["engine"] = "legacy"
        rev = self.store.checkpoint(state, "old manuscript checkpoint", status="paused")
        return rev, state

    def test_upgrade_reuses_both_packets_then_resume_requires_fresh_independent_reviews(self):
        rev, old = self.legacy()
        before = report.calls(self.store)
        config = self.store.config()
        original = self.source_file.read_bytes()
        with patch("polya.research.manage.subprocess.run", return_value=subprocess.CompletedProcess([], 0)):
            newrev = manage.upgrade(self.store)
        self.assertEqual(newrev, rev + 1)
        self.assertEqual(self.store.load(rev)[1], old)
        self.assertEqual(report.calls(self.store), before)
        self.assertEqual(self.store.config(), config)
        self.assertEqual(self.store.control()["status"], "paused")
        self.assertEqual(self.source_file.read_bytes(), original)
        new = self.state()
        self.assertEqual(new["sources"], old["sources"])
        self.assertEqual(new["literature"][0]["bibliography"]["fields"]["kind"], "local_manuscript")
        expected = deepcopy(old["evidence"])
        for key in ("E1", "E5"):
            expected[key]["status"] = "unverified"
            del expected[key]["reason"]
        self.assertEqual(new["evidence"], expected)
        self.assertFalse(literature.verified(new))
        self.assertEqual(literature.recover_manuscripts(self.store, new), [])
        self.assertEqual(workflow.run(self.store, max_steps=1, resume=True), "paused")
        self.assertEqual(self.roles(), ["literature", "literature", "source_review"])
        self.assertEqual(graph.usable(self.state(), "E1")["status"], "verified")
        self.assertEqual(self.state()["evidence"]["E5"]["status"], "unverified")
        self.run_job(steps=1)
        self.assertEqual(graph.usable(self.state(), "E5")["status"], "verified")
        self.assertEqual(self.roles().count("literature"), 2)
        self.assertEqual(self.state()["evidence"]["E3"]["status"], "rejected")

    def test_migration_cannot_regrant_access_reopen_later_claims_or_reuse_altered_responses(self):
        rev, old = self.legacy()
        denied = deepcopy(old)
        denied["sources"]["Local1"]["allow_api"] = False
        for state in (denied, dict(old, stage="prove"), dict(old, claims={"T": {}})):
            self.assertEqual(literature.recover_manuscripts(self.store, state), [])
        bad = deepcopy(old)
        bad["evidence"]["E5"]["quote"] += "!"
        with self.assertRaisesRegex(Problem, "当次研读记录"):
            literature.recover_manuscripts(self.store, bad)
        with self.store.db:
            self.store.db.execute("UPDATE calls SET result='{}' WHERE id=2")
        with patch("polya.research.manage.subprocess.run", return_value=subprocess.CompletedProcess([], 0)):
            with self.assertRaisesRegex(Problem, "校验值"):
                manage.upgrade(self.store)
        self.assertEqual(self.store.load(), (rev, old))
        self.assertEqual(self.roles(), ["literature", "literature"])
