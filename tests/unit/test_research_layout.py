"""Offline regressions for research templates and real TeX/Poppler output."""

import shutil
import subprocess
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from polya.core.errors import Problem
from polya.research import layout, paper


class ResearchLayout(unittest.TestCase):
    def test_only_exact_legacy_host_preamble_is_replaceable(self):
        body = r"\title{An example}" + "\n" + r"\begin{document}An example.\end{document}"
        legacy, updated = (p + body for p in (paper.LEGACY_PREAMBLE, paper.PREAMBLE))
        self.assertEqual(paper.current_template(legacy), updated)
        for other in (
            "",
            updated,
            "\n" + legacy,
            legacy.replace("11pt", "10pt"),
            legacy.replace(r"\title", r"\author"),
        ):
            self.assertEqual(paper.current_template(other), other)
        for control in (r"\pagestyle{plain}", r"\usepackage{mmap}", r"\hfuzz=100pt"):
            with self.assertRaises(Problem):
                paper.fragment(control)

    @unittest.skipUnless(all(shutil.which(t) for t in ("pdflatex", "pdftoppm", "pdftotext")), "TeX and Poppler")
    def test_long_title_and_large_math_delimiters_are_copyable_on_multiple_pages(self):
        # A full running title used to overflow on every subsequent page.
        # CMEX glyphs without a Unicode mapping produced control bytes in
        # pdftotext -bbox, even with no warnings from TeX.
        tex = (
            paper.PREAMBLE
            + r"""\title{Local polynomial estimates for the coefficients of finite sums of
        continuous functions on nested intervals of the real line}
\date{}
\begin{document}
\maketitle
\section{Nested intervals}
Consider the following expression.
\[
  \biggl[\int_0^1 (1-s) \biggl(1+\frac{s}{2}\biggr)\,ds\biggr]
  + \bigl(1+x\bigr) + \Bigl(1+y\Bigr).
\]
\newpage
\section{Coefficient estimates}
Both endpoints belong to the larger interval.
\end{document}
"""
        )
        pdf, result = paper.compile_article(tex, "")
        self.assertIsNotNone(pdf, result["warnings"] or result["errors"])
        pages = layout.check_pages(pdf, lambda n, _: str(n))
        self.assertEqual([item["preview"] for item in pages], ["1", "2"])
        self.assertTrue(all(item["words"] > 4 for item in pages))
        bbox = subprocess.run(
            ["pdftotext", "-bbox", "-", "-"], input=pdf, stdout=subprocess.PIPE, check=True, timeout=30
        ).stdout
        for n, page in enumerate(ElementTree.fromstring(bbox).findall(".//{*}page"), 1):
            folio = max(page.findall("{*}word"), key=lambda w: float(w.get("yMin")))
            self.assertEqual(folio.text, str(n))
            center = (float(folio.get("xMin")) + float(folio.get("xMax"))) / 2
            self.assertAlmostEqual(center, float(page.get("width")) / 2, delta=1)

    @unittest.skipUnless(shutil.which("pdflatex"), "TeX")
    def test_a_real_oversized_formula_still_blocks_delivery(self):
        tex = paper.PREAMBLE + r"\begin{document}Consider the sum.\[" + "+".join(["x"] * 55) + r"\]\end{document}"
        pdf, result = paper.compile_article(tex, "")
        self.assertIsNone(pdf)
        self.assertTrue(any(w.startswith("Overfull") for w in result["warnings"]))

    def test_malformed_poppler_output_still_fails_closed(self):
        with (
            patch.object(layout.shutil, "which", return_value="fixture"),
            patch.object(layout.subprocess, "run") as run,
        ):
            run.return_value.stdout = b"<page><word>\x01</word></page>"
            with self.assertRaisesRegex(Problem, "坐标") as exc:
                layout.check_pages(b"%PDF-test", self.fail)
            self.assertEqual(exc.exception.status, 503)

    def test_missing_coordinates_are_distinct_from_real_page_overflows(self):
        with (
            patch.object(layout.shutil, "which", return_value="fixture"),
            patch.object(layout.subprocess, "run") as run,
        ):
            for value, code in (("nan", 503), ("inf", 503), ("", 503), ("123", 422)):
                word = f'<word xMin="0" xMax="{value}" yMin="5" yMax="10">abc</word>'
                run.return_value.stdout = f'<doc><page width="100" height="200">{word * 2}</page></doc>'.encode()
                with self.subTest(value=value), self.assertRaises(Problem) as exc:
                    layout.check_pages(b"%PDF-test", self.fail)
                self.assertEqual(exc.exception.status, code)

    def test_repeated_warnings_do_not_flood_author_feedback(self):
        issue = r"Overfull \hbox (20.0pt too wide) detected at line 42"
        warnings = [issue, "Underfull box", issue, "Undefined references"]
        self.assertEqual(paper.blocking_warnings(warnings), [issue, "Undefined references"])
        self.assertEqual(len(warnings), 4)
