"""Offline fixtures for the public catalogues and evidence permissions."""
import json
from pathlib import Path
import shutil
import unittest
from urllib.parse import urlsplit, parse_qs

from research import graph, literature, manage, sources
from test_research import FACT, TARGET, OfflineCase
from workspace import Problem

INDEX = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
 <entry><id>http://arxiv.org/abs/0000.00001v2</id>
  <title>Synthetic Note</title><updated>2020-01-01T00:00:00Z</updated>
  <author><name>A. Example</name></author>
  <link rel="related" href="https://example.org/untrusted"/>
 </entry>
</feed>"""
CROSSREF = json.dumps(dict(message=dict(items=[
    dict(title=["Synthetic Note"], author=[{"family": "Example", "given": "A."}],
         DOI="10.0000/not-real", issued={"date-parts": [[2020]]}),
    dict(DOI="10.0000/absent")
]))).encode()

FIRST = r"\label{sum:left}"
LAST = r"\label{sum:even}"
QUOTE = r"""Take integers $a,b$ with $u=2a$.
\label{sum:right} Let $v=2b$.
\label{sum:add} Then $u+v=2(a+b)$.
\label{sum:even} Thus the sum is even."""
REFS = r"See \ref{sum:left} and \ref{sum:even}."
NOTE = "\n".join(["Synthetic Note", "A. Example, 2020, version 1", REFS, FIRST, QUOTE, REFS])
RANGE = dict(FACT, page="text:1", quote=QUOTE, locator="sum:left 至 sum:even")

_BASE = r"""Fix $s>0$ and $\eta>0$. For the interval $[s-\eta,s+\eta]$:
\begin{enumerate}
\item\label{part:base} The midpoint is $s$."""
_PAIR = r"""\item\label{part:low} The lower endpoint is $s-\eta$.
\item\label{part:high} The upper endpoint is $s+\eta$."""
_PROOF = r"""Write $u_\eta^-=s-\eta$ and $u_\eta^+=s+\eta$.
Then \[u_\eta^-+u_\eta^+=2s.\]"""
BALANCE_TEX = "\n".join([
    "Synthetic Note", "A. Example, 2020, version 1", r"\begin{proposition}\label{prop:balance}",
    _BASE, _PAIR, r"\end{enumerate}", r"\end{proposition}", r"\begin{proof}", _PROOF, r"\end{proof}",
])
BALANCE_FINDINGS = [
    dict(FACT, page="text:1", locator=locator, quote=quote, hypotheses="positive s and eta",
         conclusion="The midpoint is s.", proof_steps="Average the endpoints.", mapping="Use the given interval.")
    for locator, quote in [("prop:balance，part:base", _BASE), ("prop:balance，part:low 与 part:high", _PAIR),
                           (r"prop:balance 证明中的 u_\eta^- 与 u_\eta^+", _PROOF)]
]


class SourceScenarios(OfflineCase):
    def enable(self, provider, download=False):
        self.config["tools"][provider] = True
        self.config["tools"]["download_arxiv"] = download
        self.config["tools"]["share_arxiv"] = download
        self.configure(public_queries=["parity synthetic"])

    def test_arxiv_queries_are_explicit_download_is_exact_version_no_remote_instructions(self):
        self.enable("arxiv", download=True)
        self.mock("research.sources.throttle")
        self.network.side_effect = [INDEX, b"%PDF-1.4"]
        self.mock("pdf_reference.extract_pages", return_value={3: "Synthetic Note\nA. Example, 2020\n"
                   "Lemma 1. The sum of two even integers is even.\n[PDF 第 777 页]\n"})
        self.queue["literature"] = [dict(summary="original", evidence=[dict(FACT, page="pdf:3")])]
        self.run_job(steps=8)
        calls = [c.args[0] for c in self.network.call_args_list]
        self.assertEqual(len(calls), 2)
        self.assertEqual(urlsplit(calls[0]).hostname, "export.arxiv.org")
        self.assertEqual(parse_qs(urlsplit(calls[0]).query)["search_query"], ["all:parity AND all:synthetic"])
        self.assertEqual(calls[1], "https://arxiv.org/pdf/0000.00001v2")
        self.assertNotIn("SENTINEL", str(calls))
        s = self.state()
        self.assertEqual(s["evidence"]["E1"]["status"], "verified")
        doc = next(iter(s["sources"].values()))
        self.assertEqual(list(sources.pages_for(self.store, doc)), ["pdf:3"])
        self.assertEqual(doc["version"], "0000.00001v2")
        self.assertEqual((self.home / doc["original"]).read_bytes(), b"%PDF-1.4")
        self.assertEqual(s["searches"][0]["ids"], [doc["id"]])

    def test_crossref_only_metadata_cannot_be_used_as_full_text(self):
        self.enable("crossref")
        self.network.side_effect = [CROSSREF]
        s = self.run_job()
        self.assertEqual(s["stage"], "retrieve")
        self.assertEqual(self.roles(), ["catalogue"])
        self.assertIn("https://doi.org/10.0000/not-real", self.store.control()["reason"])
        self.assertEqual(len(s["sources"]), 1)
        doc = next(iter(s["sources"].values()))
        self.assertEqual(doc["access"], "unavailable")
        self.assertFalse(s["evidence"])
        self.assertEqual(self.network.call_count, 1)
        manage.add_source(self.store, doc["id"], version_name="author copy", filename=self.source_file, allow_api=True)
        self.run_job(steps=2)
        self.assertEqual(self.network.call_count, 1)
        self.assertEqual(self.roles(), ["catalogue", "literature"])

    def test_access_denied_is_retained_and_no_further_retrieval(self):
        self.enable("arxiv", download=True)
        self.mock("research.sources.throttle")
        self.network.side_effect = [INDEX, Problem(503, "HTTP 403")]
        state = self.run_job()
        self.assertIn("HTTP 403", self.store.control()["reason"])
        self.assertIn("Synthetic Note", self.store.control()["reason"])
        self.assertIn("0000.00001v2", self.store.control()["reason"])
        self.assertEqual(self.network.call_count, 2)
        self.assertEqual(self.roles(), ["catalogue"])
        self.assertFalse(state["evidence"])

    def test_no_external_search_when_disabled_or_malformed_returns(self):
        self.configure(public_queries=["explicit query"])
        self.run_job()
        self.network.assert_not_called()
        self.enable("arxiv")
        self.network.side_effect = [b"invalid"]
        s = self.run_job()
        self.assertIn("解析", s["searches"][0]["error"])
        self.assertEqual(self.roles(), [])

    def test_local_pdf_physical_page_and_integrity(self):
        if not shutil.which("pdftotext"):
            self.skipTest("needs Poppler")
        self.add(filename=Path(__file__).parent / "example" / "main.pdf")
        src = self.state()["sources"]["Note"]
        pages = sources.pages_for(self.store, src)
        self.assertIn("monotone", pages["pdf:1"])
        with self.assertRaisesRegex(Problem, "定位"):
            sources.locate(src, pages, dict(FACT, page="pdf:1"))
        (self.home / src["pages"]).write_text("{}")
        self.run_job()
        self.assertIn("版本冲突", self.store.control()["reason"])
        self.assertFalse(self.requests)

    def test_changed_relation_bridge_and_authority_history(self):
        self.add()
        self.queue["literature"] = [dict(summary="bridge", evidence=[dict(FACT, relation="bridge")])]
        self.queue["source_review"] = [lambda p, schema: dict(self.reply("source_review", p, schema), relation="bridge")]
        self.configure(max_revisions=0)
        s = self.run_job("partial")
        self.assertEqual(s["evidence"]["E1"]["status"], "verified")
        self.assertIn("桥接", s["open"][0]["reason"])
        attempt = dict(route="R", notation=[], claims=[dict(TARGET, uses=[dict(id="E1", mode="direct", bridge="")])])
        with self.assertRaisesRegex(Problem, "用途"):
            graph.plan(s, attempt)
        old = self.store.load()[0]
        self.add(replace=True, allow_api=False)
        with self.assertRaisesRegex(Problem, "授权"):
            manage.restore(self.store, old)

    def test_page_chunking_preserves_long_pages(self):
        sections = list(sources.passages({"pdf:2": "a" * (sources.PAGE_LIMIT+10), "pdf:4": "abc"}))
        self.assertEqual([len(s["pdf:2"]) for s in sections], [sources.PAGE_LIMIT, 10])
        self.assertIn("pdf:4", sections[1])
        with self.assertRaisesRegex(Problem, "普通"):
            link = self.base / "link.txt"
            link.symlink_to(self.source_file)
            self.add(filename=link)
        with self.assertRaisesRegex(Problem, "路径"):
            self.store.path("../outside")
        with self.assertRaisesRegex(Problem, "链接"):
            self.store.path("sources/escape").symlink_to(self.base)
            self.store.artifact("sources/escape/unwanted", b"bad")
        self.assertFalse((self.base / "unwanted").exists())

    def test_download_does_not_imply_api_disclosure(self):
        self.enable("arxiv", download=True)
        self.config["tools"]["share_arxiv"] = False
        self.configure()
        self.mock("research.sources.throttle")
        self.network.side_effect = [INDEX, b"%PDF-1.4"]
        self.mock("pdf_reference.extract_pages", return_value={1: "CONFIDENTIAL EXAMPLE"})
        state = self.run_job()
        doc = next(iter(state["sources"].values()))
        self.assertTrue(doc["files"])
        self.assertFalse(doc["allow_api"])
        self.assertEqual(self.roles(), ["catalogue"])
        self.assertIn("share_arxiv", self.store.control()["reason"])
        self.config["tools"]["share_arxiv"] = True
        self.configure()
        self.run_job(steps=2)
        self.assertEqual(self.roles(), ["catalogue", "literature"])
        self.assertEqual(self.network.call_count, 2)
        self.assertIn("CONFIDENTIAL EXAMPLE", self.requests[-1][2]["input"])
        self.config["tools"]["share_arxiv"] = False
        self.configure()
        self.run_job()
        self.assertIn("share_arxiv", self.store.control()["reason"])
        self.assertEqual(self.roles(), ["catalogue", "literature"])

    def test_matching_quotes_alone_do_not_identify_a_paper(self):
        self.add(title="Unrelated manuscript")
        s = self.run_job(steps=4)
        self.assertEqual(s["evidence"]["E1"]["status"], "disputed")
        self.assertNotIn("source_review", self.roles())
        self.assertFalse(s["evidence"]["E1"]["identity_checks"]["title"])
        self.assertEqual(literature.verified(s), [])

    def test_method_can_never_be_claimed_as_a_direct_theorem(self):
        self.add()
        self.configure(max_revisions=0)
        self.queue["literature"] = [dict(summary="method", evidence=[dict(FACT, relation="method")])]
        self.queue["source_review"] = [lambda p, schema: dict(
            self.reply("source_review", p, schema), relation="method")]
        s = self.run_job("partial")
        self.assertIn("自行推导", s["open"][-1]["reason"])
        self.assertNotIn("referee", self.roles())
        self.assertFalse(s["paper"])

    def test_bridge_must_be_a_separately_reviewed_dependency(self):
        self.add()
        self.queue["literature"] = [dict(summary="bridge", evidence=[dict(FACT, relation="bridge")])]
        self.queue["source_review"] = [lambda p, schema: dict(
            self.reply("source_review", p, schema), relation="bridge")]
        target = dict(TARGET, depends_on=["LemmaA"], uses=[dict(id="E1", mode="bridge", bridge="LemmaA")])
        self.queue["plan"] = [dict(route="R", decision="prove", reason="bridge", notation=[],
                                  claims=[target, dict(TARGET, id="LemmaA", kind="lemma")])]

        def prove(p, schema):
            reply = self.reply("prove", p, schema)
            if p["claim"]["id"] == "T":
                reply["source_map"][0].update(status="requires a new lemma", present="By LemmaA.")
            return reply

        self.queue["prove"] = [prove, prove]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        records = [(r, p["claim"]["id"] if r == "prove" else p["candidate"]["id"])
                   for r, p, _ in self.requests if r in ("prove", "referee")]
        self.assertEqual(records, [("prove", "LemmaA"), ("referee", "LemmaA"), ("prove", "T"), ("referee", "T")])
        graph.verify_claims(s)

    def test_all_access_requests_persist_while_author_adds_originals(self):
        self.enable("crossref")
        response = json.loads(CROSSREF)
        items = response["message"]["items"]
        items[1] = dict(items[0], DOI="10.0000/another")
        self.network.side_effect = [json.dumps(response).encode()]
        s = self.run_job()
        reason = self.store.control()["reason"]
        self.assertIn("10.0000/another", reason)
        self.assertIn("10.0000/not-real", reason)
        first, second = s["catalogue"]["selected"]
        manage.add_source(self.store, first, filename=self.source_file, allow_api=True)
        supplied = self.state()["sources"][first]
        self.assertEqual(supplied["version"], "")  # Never cite "Crossref metadata" as a local edition.
        self.assertEqual(supplied["doi"], s["sources"][first]["doi"])
        self.assertFalse(sources.complete_metadata(supplied))
        self.assertEqual(self.state()["stage"], "retrieve")
        self.run_job()
        self.assertIn(second, self.store.control()["reason"])
        self.assertNotIn(first, self.store.control()["reason"])
        manage.add_source(self.store, second, version_name="edition 2", filename=self.source_file, allow_api=True)
        self.run_job(steps=1)
        self.assertEqual(self.state()["stage"], "literature")
        self.assertEqual(self.network.call_count, 1)
        self.assertEqual(self.roles(), ["catalogue"])

    def test_explicit_rescan_repeats_search_but_resume_does_not(self):
        self.enable("crossref")
        self.network.side_effect = [CROSSREF, CROSSREF]
        self.run_job()
        self.run_job()
        self.assertEqual(self.network.call_count, 1)
        manage.sync(self.store, rescan=True)
        s = self.run_job(steps=1)
        self.assertEqual(self.network.call_count, 2)
        first, second = s["searches"]
        self.assertNotEqual(first["scope"], second["scope"])

    def test_duplicate_quote_across_two_blocks_on_one_page_is_not_unique(self):
        line = "Lemma 1. " + FACT["quote"] + "\n"
        self.source_file.write_text("Synthetic Note\nA. Example 2020\n" + line
                                    + "z" * sources.PAGE_LIMIT + line)
        self.add()
        evidence = dict(FACT, page="text:1")
        self.queue["literature"] = [dict(summary="two blocks", evidence=[evidence])] * 2
        s = self.run_job(steps=4)
        self.assertEqual([x["status"] for x in s["evidence"].values()], ["rejected", "rejected"])
        self.assertNotIn("source_review", self.roles())

    def test_tex_label_range_locates_exact_quote_but_still_requires_independent_review(self):
        path = self.base / "sums.tex"
        path.write_text(NOTE)
        self.add(filename=path)
        doc = self.state()["sources"]["Note"]
        pages = sources.pages_for(self.store, doc)
        found = sources.locate(doc, pages, RANGE)
        self.assertEqual(found["status"], "unverified")
        self.assertEqual(NOTE[found["start"]:found["end"]], QUOTE)
        literal = sources.locate(doc, pages, dict(RANGE, locator="Take integers"))
        self.assertEqual(literal["start"], found["start"])
        entire = sources.locate(doc, pages, dict(RANGE, quote=FIRST + "\n" + QUOTE))
        self.assertEqual(entire["start"], NOTE.index(FIRST))
        self.assertEqual(entire["end"], found["end"])

        self.queue["literature"] = [dict(summary="candidate", evidence=[RANGE])]
        self.queue["source_review"] = [lambda p, s: dict(self.reply("source_review", p, s), relation="related")]
        state = self.run_job(steps=2)
        self.assertEqual(state["evidence"]["E1"]["status"], "unverified")
        with self.assertRaises(Problem):
            graph.usable(state, "E1")
        reviewed = self.run_job(steps=2)
        self.assertEqual(self.roles(), ["literature", "source_review"])
        packet = self.requests[-1][1]["evidence"]
        self.assertEqual((packet["quote"], packet["locator"]), (QUOTE, RANGE["locator"]))
        self.assertNotIn("relation", packet)
        self.assertEqual(reviewed["evidence"]["E1"]["status"], "disputed")
        self.assertFalse(literature.verified(reviewed))
        with self.assertRaises(Problem):
            graph.usable(reviewed, "E1")

    def test_tex_range_rejects_inexact_quotes_and_unrelated_or_ambiguous_endpoints(self):
        doc = dict(id="Note", original="sums.tex", files={"sums.tex": "synthetic"})
        without_end = dict(RANGE, quote=QUOTE.replace(LAST, ""))
        cases = [
            ("near match", NOTE, dict(RANGE, quote=QUOTE.replace("integers", "integer"))),
            ("duplicate quote", NOTE + "\n" + QUOTE, RANGE),
            ("backwards", NOTE, dict(RANGE, locator="sum:even 至 sum:left")),
            ("same endpoint", NOTE, dict(RANGE, locator="sum:even 至 sum:even")),
            ("interior end", NOTE, dict(RANGE, locator="sum:left 至 sum:add")),
            ("missing", NOTE, dict(RANGE, locator="sum:missing 至 sum:even")),
            ("only references", NOTE.replace(FIRST, ""), RANGE),
            ("commented start", NOTE.replace(FIRST, "% " + FIRST), RANGE),
            ("escaped start", NOTE.replace(FIRST, "\\" + FIRST), RANGE),
            ("no end label", NOTE.replace(LAST, ""), without_end),
            ("duplicate start", FIRST + "\n" + NOTE, RANGE),
            ("duplicate end", NOTE + "\n" + LAST, RANGE),
            ("detached start", NOTE.replace(FIRST, FIRST + " Other material."), RANGE),
            ("distant start", NOTE.replace(FIRST, FIRST + "\n" + "z" * 3100), RANGE),
            ("distant end", NOTE.replace(LAST, "") + "\n" + "z" * 3100 + LAST, without_end),
            ("unrelated quote", NOTE, dict(RANGE, quote="A. Example, 2020, version 1")),
        ]
        for case, text, finding in cases:
            with self.subTest(case=case), self.assertRaises(Problem):
                sources.locate(doc, {"text:1": text}, finding)

    def test_only_tex_definitions_count_and_masking_preserves_quote_offsets(self):
        decoys = ["% " + FIRST, r"\begin{verbatim}", LAST, r"\end{verbatim}", r"\verb|" + FIRST + "|", "\\" + LAST]
        text = "\n".join([*decoys, NOTE])
        doc = dict(id="Note", original="sums.tex", files={"sums.tex": "synthetic"})
        found = sources.locate(doc, {"text:1": text}, RANGE)
        self.assertEqual(found["start"], text.index(QUOTE))
        plain = dict(doc, original="sums.txt", files={"sums.txt": "synthetic"})
        with self.assertRaises(Problem):
            sources.locate(plain, {"text:1": NOTE}, RANGE)

    def test_verbatim_locator_in_prose_and_overlapping_duplicate_quotes(self):
        doc = dict(id="Note", original="note.tex", files={"note.tex": "synthetic"})
        text = "1至3\n" + QUOTE
        found = sources.locate(doc, {"text:1": text}, dict(RANGE, locator="1至3"))
        self.assertEqual(found["start"], 4)
        with self.assertRaisesRegex(Problem, "多次"):
            sources.locate(doc, {"text:1": "Lemma 1 " + "a"*17},
                           dict(RANGE, locator="Lemma 1", quote="a"*16))

    def test_duplicate_endpoint_in_later_block_rejects_otherwise_unique_tex_quote(self):
        path = self.base / "long.tex"
        path.write_text(NOTE + "\n" + "x" * sources.PAGE_LIMIT + "\n" + LAST)
        self.add(filename=path)
        self.queue["literature"] = [dict(summary="candidate", evidence=[RANGE]), dict(summary="end", evidence=[])]
        state = self.run_job(steps=5)
        item = state["evidence"]["E1"]
        self.assertEqual(item["status"], "rejected")
        self.assertIn("重复", item["reason"])
        self.assertNotIn("source_review", self.roles())


class TexCompoundLocators(unittest.TestCase):
    doc = dict(id="Note", original="bounds.tex", files={"bounds.tex": "synthetic"})
    block = {"text:1": BALANCE_TEX}

    def test_proposition_items_proof_and_literal_labels_only_locate(self):
        first, pair, _ = BALANCE_FINDINGS
        singles = [dict(first, locator="prop:balance"), dict(pair, locator="part:high")]
        text = "Earlier material.\n" + BALANCE_TEX
        for finding in BALANCE_FINDINGS + singles:
            with self.subTest(locator=finding["locator"]):
                item = sources.locate_reading(self.doc, self.block, {"text:1": text}, finding)
                self.assertEqual(item["status"], "unverified")
                self.assertEqual(item["locator"], finding["locator"])
                self.assertEqual(text[item["start"]:item["end"]], finding["quote"])

    def test_compound_locators_require_tex_exact_quotes_and_unique_page_labels(self):
        plain = dict(self.doc, original="bounds.txt", files={"bounds.txt": "synthetic"})
        for finding, key in zip(BALANCE_FINDINGS, ("part:base", "part:high", "prop:balance")):
            with self.subTest(key=key):
                with self.assertRaises(Problem):
                    sources.locate(plain, self.block, finding)
                with self.assertRaises(Problem):
                    sources.locate(self.doc, self.block, dict(finding, quote=finding["quote"][:-1] + "!"))
                with self.assertRaises(Problem):
                    page = {"text:1": BALANCE_TEX + "\n" + r"\label{" + key + "}"}
                    sources.locate_reading(self.doc, self.block, page, finding)

    def test_named_items_must_belong_to_the_proposition_and_appear_in_order_in_the_quote(self):
        first, pair, _ = BALANCE_FINDINGS
        parent = r"\label{prop:balance}"
        split = r"\end{enumerate}\end{proposition}\begin{proposition}\label{prop:other}\begin{enumerate}"
        cases = [
            ("commented parent", BALANCE_TEX.replace(parent, "%" + parent), first),
            ("another proposition", BALANCE_TEX.replace(_PAIR, split + "\n" + _PAIR), pair),
            ("missing child", BALANCE_TEX, dict(first, locator="prop:balance，part:missing")),
            ("outside quote", BALANCE_TEX, dict(pair, locator="prop:balance，part:base 与 part:high")),
            ("reversed", BALANCE_TEX, dict(pair, locator="prop:balance，part:high 与 part:low")),
            ("same child", BALANCE_TEX, dict(pair, locator="prop:balance，part:low 与 part:low")),
        ]
        for name, text, finding in cases:
            with self.subTest(case=name), self.assertRaises(Problem):
                sources.locate(self.doc, {"text:1": text}, finding)

    def test_symbols_must_appear_in_the_immediately_following_untitled_proof(self):
        proof = BALANCE_FINDINGS[2]
        opening = r"\begin{proof}"
        for replacement in [opening + "[Separate result]", r"\begin{proof}Done.\end{proof}" + opening,
                            r"\begin{proposition}Another result.\end{proposition}" + opening]:
            with self.subTest(opening=replacement), self.assertRaises(Problem):
                sources.locate(self.doc, {"text:1": BALANCE_TEX.replace(opening, replacement)}, proof)
        for locator in [r"prop:balance 证明中的 u_\eta^- 与 u_\theta^+",
                        r"prop:balance 结论附近的 u_\eta^- 与 u_\eta^+"]:
            with self.subTest(locator=locator), self.assertRaises(Problem):
                sources.locate(self.doc, self.block, dict(proof, locator=locator))
        comment = r"Only $u_\eta^-$ occurs here. % $u_\eta^+$"
        with self.assertRaises(Problem):
            sources.locate(self.doc, {"text:1": BALANCE_TEX.replace(_PROOF, comment)}, dict(proof, quote=comment))

    def test_nested_items_cannot_be_presented_as_siblings(self):
        pair = BALANCE_FINDINGS[1]
        nested = _PAIR.replace("\n", "\n" + r"\begin{enumerate}" + "\n") + r"\end{enumerate}"
        with self.assertRaisesRegex(Problem, "列表"):
            sources.locate(self.doc, {"text:1": BALANCE_TEX.replace(_PAIR, nested)}, dict(pair, quote=nested))

    def test_quotes_cannot_reverse_math_delimiters_or_truncate_a_symbol(self):
        proof = BALANCE_FINDINGS[2]
        between = r"$ text contains u_\eta^- and u_\eta^+ outside math $"
        truncated = r"$u_\eta^- is paired with u_\eta^+"
        for quote, body in [(between, "$X" + between + "Y$"), (truncated, truncated + "x$")]:
            with self.subTest(quote=quote), self.assertRaisesRegex(Problem, "记号"):
                sources.locate(self.doc, {"text:1": BALANCE_TEX.replace(_PROOF, body)}, dict(proof, quote=quote))

