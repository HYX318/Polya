"""Local retrieval returns only slices of synthetic originals."""
from copy import deepcopy
import unittest

from research.lookup import find, heading_hints


class TargetedLookup(unittest.TestCase):
    def test_missing_section_offers_only_headings_and_adjacent_labels(self):
        pages = {"text:1": r"""% \section{Inactive}
\section*{Introduction} PRIVATE PARAGRAPH \label{not:adjacent}
\section[TOC]{Examples}
\subsection{A nonlocal dispersal equation} % PRIVATE COMMENT
\label{sec:nonlocal}
PRIVATE EQUATION
\subsubsection{Technicalities} MORE TEXT
\begin{verbatim}\section{Inactive}\end{verbatim}
\appendix \section{Unrelated}
""", "pdf:1": r"\section{Ignored}"}
        self.assertEqual(find(pages, "section 6.2"), {})
        self.assertEqual(heading_hints(pages), [
            "Introduction", "Examples", r"A nonlocal dispersal equation \label{sec:nonlocal}"])
        self.assertFalse(heading_hints({"text:1": "\\section{Missing\n\nPRIVATE}"}))

    def test_heading_list_is_bounded_independently_of_snippet_budget(self):
        for size in (10, 100):
            pages = {"text:1": (r"\section{" + "x" * size + "} PRIVATE\n") * 50}
            hints = heading_hints(pages)
            self.assertEqual(hints, ["x" * size] * min(20, 1000 // size))

    def test_unique_title_takes_priority_over_body_mentions_and_stops_at_peer(self):
        title = "A nonlocal dispersal equation"
        target = "\\subsection[TOC]{A nonlocal\n  dispersal equation}\\label{sec:model}\nONLY THIS\n"
        pages = {"text:1": title, "text:2": "Earlier mention of " + title,
                 "text:3": "BEFORE\n" + target + r"\subsection{Other} AFTER"}
        self.assertEqual(find(pages, title), {"text:3": target})
        self.assertEqual(find(pages, "sec:model"), {"text:3": target})
        self.assertEqual(find(pages, title.upper(), limit=50), {"text:3": target[:50]})
        self.assertFalse(find({**pages, "text:4": target}, title))

    def test_numbered_tex_section_is_exact_and_scoped(self):
        target = r"""\subsection[Short]{The {scalar} model}
We keep the original   spacing and accented text é.
\[f(x) = ax.\]
\subsubsection{Details} More in this model.
"""
        before = r"""\section*{Overview}
% \section{Commented out}
\begin{verbatim}\section{Literal}\end{verbatim}
\verb|\section{Inactive}|
\\section{Escaped}
\section{One}\subsection{Reset this counter}
\section{Two}\section{Three}\section{Four}\section{Five}
\section{Six}
\subsection*{Overview}
\subsection{Prior material} NOT FOR THIS REQUEST
"""
        pages = {"text:1": before + target + r"\subsection{Later} AFTER"}
        for q in ("section 6.2", "§6.2", "第 6.2 节", "Section 6.2 model", "查找第6.2节的方程"):
            with self.subTest(query=q):
                self.assertEqual(find(pages, q), {"text:1": target})
        self.assertEqual(find(pages, "sec. 6.2.1"), {"text:1": target[target.index(r"\subsubsection"):]})
        self.assertEqual(find(pages, "section 6.2", limit=60), {"text:1": target[:60]})
        for q in ("section 6.20", "section 6.2a", "section 6.2–6.3", "section 6.2 and §6.1", "section 7.1"):
            self.assertEqual(find(pages, q), {})

    def test_sections_stop_at_appendix_starred_sibling_or_file_boundary(self):
        start = r"\section{Model} Exact scope."
        for boundary in (r"\section*{Notes}", r"\appendix", r"\end{document}", r"\input{private}"):
            pages = {"text:1": start + boundary + r"\section{Appendix} SECRET"}
            self.assertEqual(find(pages, "§1"), {"text:1": start})
        for before in (r"\appendix", r"\chapter{External}", r"\setcounter{section}{2}", r"\include{another}"):
            self.assertEqual(find({"text:1": before + start}, "section 1"), {})
        pages = {"text:1": r"\section{Overview}", "text:2": start, "text:3": "more",
                 "text:4": "Must not include third page."}
        self.assertEqual(find(pages, "§2"), {"text:2": start, "text:3": "more"})

    def test_exact_tex_label_does_not_use_cross_references_or_duplicate_definitions(self):
        text = r"\label{lem:estimate} A local bound."
        pages = {"text:1": r"\ref{lem:estimate} \label{lem:estimate-2} % \label{lem:estimate}",
                 "text:2": "x" * 100 + text}
        for query in ("lem:estimate", r"\label{lem:estimate}"):
            self.assertEqual(find(pages, query, limit=50), {"text:2": pages["text:2"][-50:]})
        self.assertFalse(find(pages, "lem:missing"))
        self.assertFalse(find(pages, "lem:Estimate"))
        self.assertFalse(find({**pages, "text:3": text}, "lem:estimate"))

    def test_pdf_pages_are_physical_and_numbered_without_fallback(self):
        pages = {"pdf:1": "Wrong: page 7", "pdf:7": "Start" + " x" * 2000}
        for q in ("pdf:7", "Page 7", "p. 7", "第7页"):
            self.assertEqual(find(pages, q, limit=51), {"pdf:7": pages["pdf:7"][:51]})
        self.assertFalse(find(pages, "pdf:2"))
        self.assertFalse(find({"text:7": "page 7"}, "page 7"))

    def test_phrase_ranking_preserves_raw_text_and_fallback_requires_specific_words(self):
        pages = {"pdf:1": "A kernel for a convolution.", "pdf:2": "The convolution\n  KERNEL."}
        self.assertEqual(find(pages, "convolution kernel"), {"pdf:2": pages["pdf:2"]})
        self.assertEqual(find({"pdf:1": pages["pdf:1"]}, "convolution kernel"), {"pdf:1": pages["pdf:1"]})
        self.assertFalse(find({"pdf:1": "kernel " + "abc " * 150 + "convolution"}, "convolution kernel"))
        self.assertFalse(find(pages, "convolution unicorn"))
        self.assertFalse(find(pages, "convolution kernel 4"))
        self.assertFalse(find({"pdf:1": "Lemma 1.2. Bound."}, "Lemma 1"))
        self.assertEqual(find({"pdf:1": "Lemma 1. Bound."}, "Lemma 1"), {"pdf:1": "Lemma 1. Bound."})
        self.assertEqual(find({"pdf:7": "第三变量的连续性"}, "连续性"), {"pdf:7": "第三变量的连续性"})

    def test_bounded_slices_cannot_mutate_documents_or_expand_budget(self):
        pages = {f"pdf:{n}": "A" * 5000 + " spectral gap " + "B" * 5000 for n in range(5, 9)}
        before = deepcopy(pages)
        for limit in (10, 12, 13, 24, 50, 305, 3200, 100_000):
            hits = find(pages, "spectral gap", limit=limit)
            self.assertLessEqual(sum(map(len, hits.values())), min(3200, limit))
            self.assertLessEqual(len(hits), 2)
            if limit >= 24:
                self.assertEqual(len(hits), 2)
            for k, text in hits.items():
                self.assertIn(text, pages[k])
                self.assertIn("spectral gap", text)
        self.assertEqual(pages, before)

    def test_empty_broad_and_regex_queries_cannot_select_all_text(self):
        pages = {"text:1": "The model theorem. 全文 " + "a" * 2000}
        for q in ("", " ", "a", ".*", "(a+)+$", "the model", "全文", "theorem", "a" * 161, None):
            self.assertFalse(find(pages, q))
        for n in (-1, 0, None, 0.1, True):
            self.assertFalse(find(pages, "The model theorem", limit=n))
