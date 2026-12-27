"""Offline output checks for a local, undated TeX manuscript."""
from copy import deepcopy
import shutil
import unittest

from research import manage, paper, report
from test_research import FACT, OfflineCase
from test_research_local_bib import reading
from workspace import Problem


class ManuscriptOutput(OfflineCase):
    def setUp(self):
        super().setUp()
        path = self.base / "private-draft.tex"
        path.write_text(r"""\documentclass{article}
\title{Synthetic Note}
\author{A. Example}
\begin{document}
\maketitle
Lemma 1. The sum of two even integers is even.
\end{document}
""")
        manage.add_source(self.store, None, filename=path, allow_api=True)
        self.queue["literature"] = [dict(reading(year="", version=""), evidence=[dict(FACT, page="text:1")])]

    def test_report_distinguishes_proposal_from_checked_manuscript(self):
        pending = self.run_job(steps=2)
        text = report.markdown(pending, report.status(self.store))
        self.assertIn("本地手稿（未注明年份）　书目待核对", text)
        self.assertNotIn("书目已独立核对", text)
        with self.assertRaises(Problem):
            paper.bibliography(pending, ["Local1"])

        state = self.run_job(steps=2)
        text = report.markdown(state, report.status(self.store))
        self.assertIn("本地手稿（未注明年份）　书目已独立核对", text)
        self.assertIn("书目提取 #1，独立核对 #2", text)
        self.assertNotIn("书目待核对", text)
        self.assertIn(state["sources"]["Local1"]["version"], text)
        bib = paper.bibliography(state, ["Local1"])
        self.assertIn("@unpublished{Local1,", bib)
        self.assertIn("Local manuscript, undated.", bib)
        self.assertIn(state["sources"]["Local1"]["version"], bib)
        self.assertNotIn("private-draft", bib)
        self.assertNotRegex(bib, r"(?i)\b(year|doi|journal|publisher|url)\s*=")
        # An unrelated rejected quote cannot promote or hide the checked one.
        mixed = dict(state, evidence={"E0": dict(source="Local1", status="rejected"), **state["evidence"]})
        self.assertEqual(paper.bibliography(mixed, ["Local1"]), bib)
        for missing in ("metadata_receipt", "evidence", "seal"):
            with self.subTest(missing=missing), self.assertRaises(Problem):
                invalid = deepcopy(state)
                if missing == "metadata_receipt":
                    del invalid["sources"]["Local1"]["metadata_receipt"]
                elif missing == "evidence":
                    invalid["evidence"].clear()
                else:
                    del invalid["evidence"]["E1"]["seal"]
                paper.bibliography(invalid, ["Local1"])

    @unittest.skipUnless(all(shutil.which(t) for t in ("pdflatex", "latexmk", "bibtex", "pdftotext",
                                                       "pdftoppm")), "TeX and Poppler integration")
    def test_undated_reference_compiles_with_plain_bibtex(self):
        self.config["tools"]["compile"] = True
        self.configure()
        state = self.run_job("awaiting_acceptance")
        dest = self.home / state["delivery"]["base"]
        self.assertIn(r"\cite{Local1}", (dest / "main.tex").read_text())
        self.assertEqual((dest / "references.bib").read_text(), paper.bibliography(state, ["Local1"]))
        self.assertNotIn("empty year", state["build"]["log"].lower())
        self.assertTrue((dest / "main.pdf").read_bytes().startswith(b"%PDF-"))
