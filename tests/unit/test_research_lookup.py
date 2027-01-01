"""Local retrieval returns only slices of synthetic originals."""

import unittest
from copy import deepcopy

from polya.core.errors import Problem
from polya.research import demand, lookup, sources
from polya.research.lookup import find, heading_hints, phrase_pattern


class TargetedLookup(unittest.TestCase):
    def test_comparison_keeps_verbatim_neighbours_separate_in_both_directions(self):
        pages = {
            "pdf:2": "The following argument uses Definition 1.2.",
            "pdf:3": "Preamble. " * 225 + "\nDeﬁnition 1.2. The index is even when\n(1.3)",
            "pdf:4": "the index is twice an integer.\n(1.4)\nAfter extension, the parity persists." + " x" * 1500,
            "pdf:5": "NOT PART OF THE DEFINITION",
        }
        for query in ("Definition 1.2", "Deﬁnition 1.2", "pdf:3", "第 3 页", "pdf:4", "After extension"):
            with self.subTest(query=query):
                block = lookup.comparison(pages, query)
                self.assertEqual(list(block), ["pdf:3", "pdf:4"])
                self.assertTrue(lookup.adjacent(pages, block))
                self.assertIn("Deﬁnition 1.2.", block["pdf:3"])
                self.assertIn("After extension", block["pdf:4"])
                self.assertLessEqual(sum(map(len, block.values())), lookup.MAX_CHARS)
                windows = demand.read_windows(pages, block)
                self.assertEqual(lookup.slices(pages, windows), block)
                windows["pdf:4"]["end"] -= 1
                with self.assertRaises(Problem):
                    lookup.slices(pages, windows)
        self.assertEqual(find(pages, "pdf:3"), {"pdf:3": pages["pdf:3"]})
        with self.assertRaises(Problem):
            sources.quote_position(block, "pdf:3", block["pdf:3"][-20:] + block["pdf:4"][:30])

    def test_late_heading_and_short_continuation_before_another_statement(self):
        pages = {
            "pdf:3": "上文。" * 1600 + "\n定义 1.2. 设一个整数满足以下条件，",
            "pdf:4": "存在另一个整数，使原数等于这个整数的两倍。\n引理 1.3. OMIT",
        }
        self.assertNotIn("定义", find(pages, "pdf:3")["pdf:3"])
        for query in ("第 3 页", "p. 4", "定义 1.2", "定义1.2", "存在另一个整数"):
            with self.subTest(query=query):
                block = lookup.comparison(pages, query)
                self.assertIn("定义 1.2", block["pdf:3"])
                self.assertIn("两倍", block["pdf:4"])
                self.assertNotIn("OMIT", block["pdf:4"])
                self.assertEqual(sum(map(len, block.values())), lookup.MAX_CHARS)
                windows = demand.read_windows(pages, block)
                self.assertEqual(windows["pdf:3"]["end"], len(pages["pdf:3"]))
                self.assertEqual(lookup.slices(pages, windows), block)

    def test_no_crossing_a_gap_a_new_item_or_an_unrelated_match(self):
        line = "Definition 1.2. Only this page."
        for pages in (
            {"pdf:3": line, "pdf:5": "Content of the fifth page."},
            {"pdf:3": line, "pdf:4": "Definition 1.20. Something else."},
            {"text:3": line, "text:4": "Text segments do not count as PDF pages."},
            {"pdf:3": line + " x" * 1400, "pdf:4": "Unrelated material on the next page."},
        ):
            self.assertEqual(lookup.comparison(pages, "Definition 1.2"), find(pages, "Definition 1.2"))
            self.assertFalse(lookup.comparison(pages, "Definition 1.21"))
        pages = {"pdf:3": line, "pdf:4": "More about the same definition.\nLemma 1.3. OMIT"}
        self.assertNotIn("OMIT", lookup.comparison(pages, "pdf:3")["pdf:4"])
        pages["pdf:3"] = "Earlier result with a different label.\n" + line
        self.assertEqual(list(lookup.comparison(pages, "Earlier result")), ["pdf:3"])

    def test_numbered_query_with_printed_punctuation_keeps_item_boundaries(self):
        pages = {
            "pdf:2": "See Lemma 2.7.",
            "pdf:3": "Lemma 2.70. Different result.",
            "pdf:4": "Lemma 2.7.1. Nested result.",
            "pdf:14": "Lemma 2.7. The asserted implication follows.",
        }
        expected = {"pdf:14": pages["pdf:14"]}
        for query in ("Lemma 2.7.", "lemma 2.7。", "Lemma 2.7：", "Lemma 2.7 ."):
            with self.subTest(query=query):
                self.assertEqual(lookup.comparison(pages, query), expected)
                self.assertEqual(find(pages, query, limit=24), find(pages, "Lemma 2.7", limit=24))
                self.assertTrue(phrase_pattern(query).search("Lemma 2.7"))
                self.assertFalse(phrase_pattern(query).search("Lemma 2.7.1"))
        self.assertEqual(find({"pdf:1": "引理2.7 结论成立。"}, "引理 2.7。"), {"pdf:1": "引理2.7 结论成立。"})
        self.assertFalse(find(pages, "Lemma 2.7.."))
        self.assertFalse(find(pages, "2.7."))
        self.assertFalse(find(pages, "Lemma 2.8."))
        self.assertFalse(phrase_pattern("some phrase.").search("some phrase"))

    def test_numbered_definitions_prefer_the_original_heading_over_prior_mentions(self):
        text = "A note on eﬀective diﬀusion.\n" * 70 + "Deﬁnition 1.2. The orbit is dense in the torus."
        pages = {
            "pdf:1": "We use Definition 1.2 below.",
            "pdf:2": "See Definition 1.2.",
            "pdf:3": text,
            "pdf:4": "Definition 1.20. Different terminology.",
        }
        for query in ("Definition 1.2", "Deﬁnition 1.2", "DEFINITION 1.2"):
            found = find(pages, query, limit=60)
            self.assertEqual(list(found), ["pdf:3"])
            self.assertIn(found["pdf:3"], text)
            self.assertIn("Deﬁnition 1.2", found["pdf:3"])
            self.assertEqual(len(found["pdf:3"]), 60)
            label = "Deﬁnition 1.2"
            self.assertEqual(find(pages, query, limit=len(label)), {"pdf:3": label})
        self.assertFalse(find(pages, "Definition 1"))
        self.assertFalse(find(pages, "Definition"))
        self.assertFalse(find({"pdf:4": pages["pdf:4"]}, "Definition 1.2"))
        self.assertTrue(phrase_pattern("effective diffusion").search("eﬀective diﬀusion"))
        self.assertTrue(phrase_pattern("aﬃne ﬂow").search("affine flow"))
        self.assertFalse(phrase_pattern("Lemma 1.2").search("Lemma 1x2"))

    def test_ligature_search_never_relaxes_verbatim_evidence(self):
        line = "Deﬁnition 1.2. A positive orbit is bounded."
        block = find({"pdf:9": line}, "Definition 1.2")
        self.assertEqual(sources.quote_position(block, "pdf:9", line), 0)
        with self.assertRaisesRegex(Problem, "完全相同"):
            sources.quote_position(block, "pdf:9", line.replace("ﬁ", "fi"))

    def test_missing_section_offers_only_headings_and_adjacent_labels(self):
        pages = {
            "text:1": r"""% \section{Inactive}
\section*{Introduction} PRIVATE PARAGRAPH \label{not:adjacent}
\section[TOC]{Examples}
\subsection{A nonlocal dispersal equation} % PRIVATE COMMENT
\label{sec:nonlocal}
PRIVATE EQUATION
\subsubsection{Technicalities} MORE TEXT
\begin{verbatim}\section{Inactive}\end{verbatim}
\appendix \section{Unrelated}
""",
            "pdf:1": r"\section{Ignored}",
        }
        self.assertEqual(find(pages, "section 6.2"), {})
        self.assertEqual(
            heading_hints(pages), ["Introduction", "Examples", r"A nonlocal dispersal equation \label{sec:nonlocal}"]
        )
        self.assertFalse(heading_hints({"text:1": "\\section{Missing\n\nPRIVATE}"}))

    def test_heading_list_is_bounded_independently_of_snippet_budget(self):
        for size in (10, 100):
            pages = {"text:1": (r"\section{" + "x" * size + "} PRIVATE\n") * 50}
            hints = heading_hints(pages)
            self.assertEqual(hints, ["x" * size] * min(20, 1000 // size))

    def test_unique_title_takes_priority_over_body_mentions_and_stops_at_peer(self):
        title = "A nonlocal dispersal equation"
        target = "\\subsection[TOC]{A nonlocal\n  dispersal equation}\\label{sec:model}\nONLY THIS\n"
        pages = {
            "text:1": title,
            "text:2": "Earlier mention of " + title,
            "text:3": "BEFORE\n" + target + r"\subsection{Other} AFTER",
        }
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
        self.assertEqual(find(pages, "sec. 6.2.1"), {"text:1": target[target.index(r"\subsubsection") :]})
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
        pages = {
            "text:1": r"\section{Overview}",
            "text:2": start,
            "text:3": "more",
            "text:4": "Must not include third page.",
        }
        self.assertEqual(find(pages, "§2"), {"text:2": start, "text:3": "more"})

    def test_exact_tex_label_does_not_use_cross_references_or_duplicate_definitions(self):
        text = r"\label{lem:estimate} A local bound."
        pages = {
            "text:1": r"\ref{lem:estimate} \label{lem:estimate-2} % \label{lem:estimate}",
            "text:2": "x" * 100 + text,
        }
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
