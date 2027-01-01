import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polya.core.errors import Problem
from polya.manuscript.workspace import Workspace

MAIN = r"""\documentclass{article}
\newtheorem{fact}{Lemma}
\begin{document}
\section{Limits}
\begin{fact}\label{L}A local limit.\end{fact}
\begin{lemma}\label{T}Two parts.\begin{enumerate}\item\label{part:a}A.\end{enumerate}\end{lemma}
\input{chap/proofs}
\bibliography{refs}
\end{document}
"""
PROOF = r"""% 中文 🐈 é
\begin{proof}[Proof of \ref{T}\ref{part:a}]
It is clear that $x\leq y$. We identify this vector as a constant function.
\end{proof}
\section{Elsewhere}
\begin{proof}[Proof of \ref{T}, (ii)]See \ref{L}.\end{proof}
\begin{proof}[Part three of \ref{T}]See \cite{Source}.\end{proof}
\begin{definition}[Limit]A limit.\end{definition}
\begin{equation}\label{eq:x}x=1\end{equation}
"""


class FilesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "paper"
        self.root.mkdir()
        (self.root / "chap").mkdir()
        (self.root / "main.tex").write_text(MAIN)
        (self.root / "Coverletter.tex").write_text(r"\documentclass{letter}")
        (self.root / "old.tex").write_text(r"\begin{lemma}\label{old}Old.\end{lemma}")
        self.proof = self.root / "chap/proofs.tex"
        self.proof.write_bytes(PROOF.replace("\n", "\r\n").encode())
        (self.root / "refs.bib").write_text("@article{Source, title={Test}}")
        self.ws = Workspace(self.root, "wid", self.base / "data")
        self.ids = {f["path"]: f["id"] for f in self.ws.files()}
        self.main = self.ids["main.tex"]
        self.out = self.ws.outline(self.main)
        self.claim = self.out["claims"][1]
        self.frozen = self.ws.freeze(
            self.main, self.out["revision"], [{"range_id": self.claim["proofs"][0]["id"]}], "polish"
        )

    def candidate(self, before="It is clear that", after="Thus", key="p1"):
        return dict(id=key, target_id=self.frozen["targets"][0]["id"], before=before, after=after)

    def test_reading_order_reconstructs_included_source_in_place(self):
        assembled = b"".join(self.ws.bytes(r["file_id"])[r["start"] : r["end"]] for r in self.out["reading_order"])
        expected = MAIN.split(r"\end{document}")[0].encode().replace(rb"\input{chap/proofs}", self.proof.read_bytes())
        self.assertEqual(assembled, expected)

    def test_read_only_context_preserves_numbered_assumptions_and_local_definitions(self):
        (self.root / "main.tex").write_text(r"""\documentclass{article}
\begin{document}
\section{First}
Set $Z_s:=A$. Old meaning.
\section{Local system}
Throughout this section $f$ is periodic. Denote by $Z$ its equilibria.
\begin{equation}\label{eq:r}r(p)=1\end{equation}
Let $\rho(p)$ be its radius. Let $Z_{s}:=\{p\in Z:\rho(p)<1\}$.

\begin{enumerate}
\item[(H1)]\label{hyp:a} Positivity, including $\alpha$ and
\input{chap/part}
\item\textbf{Stability.}\label{hyp:b} A lower bound.
\begin{enumerate}\item\label{hyp:sub}A nested case.\end{enumerate}
\begin{equation}\label{eq:s}x=1\end{equation}
\end{enumerate}
\paragraph{Boundary hypothesis}\label{hyp:boundary}The endpoints are fixed.
\paragraph{Unrelated paragraph}An independent observation.
\begin{lemma}\label{L}Outside result.\end{lemma}
\begin{proof}Set $Z_s:=B$. Proof-local text.\end{proof}
\end{document}""")
        (self.root / "chap/part.tex").write_bytes("精确界 🌱.\r\n".encode())
        out = self.ws.outline(self.main)
        passages = out["context_passages"]

        def source(p):
            return b"".join(self.ws.bytes(r["file_id"])[r["start"] : r["end"]] for r in p["ranges"]).decode()

        defs = [p for p in passages if "Z_s" in p["symbols"]]
        self.assertEqual([p["section_id"] for p in defs], [s["id"] for s in out["sections"]])
        self.assertEqual(set(defs[-1]["symbols"]), {"Z", "Z_s", r"\rho"})
        self.assertIn("Throughout this section", source(defs[-1]))
        self.assertIn(r"\end{equation}", source(defs[-1]))
        items = {p["labels"][0]: p for p in passages if p["kind"] == "item"}
        self.assertEqual(set(items), {"hyp:a", "hyp:b", "hyp:sub"})
        self.assertEqual([r["path"] for r in items["hyp:a"]["ranges"]], ["main.tex", "chap/part.tex"])
        self.assertIn("精确界 🌱.", source(items["hyp:a"]))
        self.assertNotIn("Stability", source(items["hyp:a"]))
        self.assertEqual(items["hyp:b"]["labels"], ["hyp:b"])
        (boundary,) = [p for p in passages if "hyp:boundary" in p["labels"]]
        self.assertIn("endpoints are fixed", source(boundary))
        self.assertNotIn("independent observation", source(boundary))
        self.assertNotIn("Outside result", "".join(map(source, passages)))
        self.assertNotIn("Proof-local", "".join(map(source, passages)))
        with self.assertRaises(Problem):
            self.ws.freeze(self.main, out["revision"], [{"range_id": items["hyp:a"]["ranges"][0]["id"]}], "joint")

    def test_definition_symbols_come_from_the_left_hand_side(self):
        from polya.manuscript.analysis import defined_symbols

        self.assertEqual(defined_symbols(r"$A_s:=B,\quad C(u):=D$"), ["A_s", "C"])
        self.assertEqual(
            defined_symbols(
                r"We define \[\int f(y)\,dy := 2.\] "
                r"Here $\mathrm{P.V.}$ denotes the principal value."
            ),
            [],
        )

    def test_reading_preamble_follows_project_macros_and_stops_before_body(self):
        (self.root / "mathdefs.tex").write_text(r"\newcommand{\RR}{\mathbb R}")
        (self.root / "paper.sty").write_text(r"\newtheorem{assertion}{Proposition}")
        (self.root / "main.tex").write_text(
            r"\documentclass{article}\usepackage{paper}\input{mathdefs}"
            "\n% " + r"\begin{document}" + "\n" + MAIN
        )
        preamble = self.ws.outline(self.main)["reading_preamble"]
        self.assertIn(r"\newcommand{\RR}", preamble)
        self.assertIn(r"\newtheorem{assertion}", preamble)
        self.assertIn(r"\newtheorem{fact}", preamble)
        self.assertNotIn("A local limit.", preamble)

    def test_scope(self):
        self.assertEqual([c["label"] for c in self.out["claims"]], ["L", "T", ""])
        self.assertEqual(self.out["claims"][0]["kind"], "lemma")
        self.assertFalse(self.out["claims"][0]["proofs"])
        self.assertEqual(self.out["claims"][0]["referenced_by"], ["T"])
        self.assertEqual(len(self.claim["proofs"]), 3)
        self.assertEqual(self.claim["part_labels"], ["part:a"])
        self.assertEqual(self.claim["refs"], ["L"])
        self.assertEqual(self.out["equations"][0]["label"], "eq:x")
        self.assertEqual(self.out["bibliography"][0]["key"], "Source")
        self.assertEqual(set(self.out["files"]), {self.main, self.ids["chap/proofs.tex"], self.ids["refs.bib"]})
        self.assertTrue(all("无证明" not in w for w in self.out["warnings"]))
        for r in self.claim["proofs"]:
            self.assertTrue(self.proof.read_bytes()[r["start"] : r["end"]].startswith(b"\\begin{proof}"))

    def test_select_and_shift(self):
        orig = self.proof.read_bytes()
        change = self.ws.apply(self.frozen, [self.candidate()])
        self.assertFalse(self.ws.stale(self.frozen))
        self.ws.apply(self.frozen, [self.candidate("We identify", "We regard", "p2")])
        self.assertEqual(
            self.proof.read_bytes(), orig.replace(b"It is clear that", b"Thus").replace(b"We identify", b"We regard")
        )
        self.ws.undo(change["id"])
        self.assertEqual(self.proof.read_bytes(), orig.replace(b"We identify", b"We regard"))
        with self.assertRaises(Problem):
            self.ws.undo(change["id"])

    def test_external_edit_and_undo(self):
        change = self.ws.apply(self.frozen, [self.candidate()])
        current = self.proof.read_bytes().replace(b"this vector", b"my new vector")
        self.proof.write_bytes(current)
        with self.assertRaises(Problem) as caught:
            self.ws.apply(self.frozen, [self.candidate("We identify", "We regard", "p2")])
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(current, self.proof.read_bytes())
        self.ws.undo(change["id"])
        self.assertEqual(current.replace(b"Thus", b"It is clear that"), self.proof.read_bytes())

    def test_stale_dependency(self):
        (self.root / "refs.bib").write_text("@article{Source, title={New}}")
        self.assertTrue(self.ws.stale(self.frozen))
        with self.assertRaises(Problem):
            self.ws.apply(self.frozen, [self.candidate()])

    def test_invalid_ranges_and_protected_bits(self):
        r = self.claim["proofs"][0]
        src = self.ws.read(r["file_id"])
        emoji = src["text"].encode().index("🐈".encode())
        with self.assertRaises(Problem):
            self.ws.freeze(
                self.main,
                self.out["revision"],
                [dict(file_id=r["file_id"], start=emoji + 1, end=emoji + 4, revision=src["revision"])],
                "joint",
            )
        orig = self.proof.read_bytes()
        for bad in [
            self.candidate(r"\leq", "<"),
            self.candidate("See", "Show"),
            self.candidate("constant", "unique"),
            self.candidate("i", "x"),
            dict(self.candidate(), file_id=self.main),
            dict(self.candidate(), target_id="other"),
        ]:
            with self.subTest(bad=bad):
                with self.assertRaises(Problem):
                    self.ws.apply(self.frozen, [bad])
                self.assertEqual(self.proof.read_bytes(), orig)

    def test_extra_references_and_local_package(self):
        paper_cls = self.root / "local.cls"
        paper_cls.write_text(r"\LoadClass{article}\RequirePackage{defs}")
        style = self.root / "defs.sty"
        style.write_text(r"\newtheorem{result}{Theorem}")
        main = self.root / "main.tex"
        main.write_text(
            MAIN.replace("article", "local")
            .replace("fact}\\label{L}", "result}\\label{L}")
            .replace(r"\end{fact}", r"\end{result}")
        )
        out = self.ws.outline(self.main)
        claim = out["claims"][0]
        self.assertEqual(claim["kind"], "theorem")
        self.assertEqual(claim["id"], "L")
        fr = self.ws.freeze(self.main, out["revision"], [{"range_id": claim["statement"][0]["id"]}], "joint")
        style.write_text(style.read_text() + "\n% added")
        self.assertTrue(self.ws.stale(fr))
        out = self.ws.outline(self.main)
        fr = self.ws.freeze(self.main, out["revision"], [{"range_id": claim["statement"][0]["id"]}], "joint")
        fid = self.ids["old.tex"]
        fr["extra_revisions"] = {fid: self.ws.read(fid)["revision"]}
        self.assertFalse(self.ws.stale(fr))
        (self.root / "old.tex").write_text("% changed")
        self.assertTrue(self.ws.stale(fr))

    def test_do_not_undo_a_duplicate_after_the_original_was_changed(self):
        changed = self.ws.apply(self.frozen, [self.candidate()])
        now = self.proof.read_bytes().replace(b"Thus", b"Author wording") + b"\nThus\n"
        self.proof.write_bytes(now)
        with self.assertRaises(Problem) as caught:
            self.ws.undo(changed["id"])
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(now, self.proof.read_bytes())

    def test_transaction_and_rollback(self):
        fr = self.ws.freeze(
            self.main,
            self.out["revision"],
            [{"range_id": self.claim["statement"][0]["id"]}, self.frozen["selections"][0]],
            "joint",
        )
        ps = [
            dict(self.candidate("Two parts.", "Two pieces."), id="p0", target_id=fr["targets"][0]["id"]),
            dict(self.candidate(), target_id=fr["targets"][1]["id"]),
        ]
        write = self.ws._replace

        def fail_on_second(fid, before, after):
            if b"Thus" in after:
                raise OSError("synthetic failure")
            write(fid, before, after)

        with patch.object(self.ws, "_replace", side_effect=fail_on_second):
            with self.assertRaises(OSError):
                self.ws.apply(fr, ps)
        self.assertEqual(MAIN, (self.root / "main.tex").read_text())
        self.assertTrue(self.ws.changes()[0]["status"] == "rolled_back")
        change = self.ws.apply(fr, ps)
        self.ws.undo(change["id"])
        self.assertEqual(MAIN, (self.root / "main.tex").read_text())
        self.assertEqual(PROOF.replace("\n", "\r\n").encode(), self.proof.read_bytes())

    def test_isolation_and_symlinks(self):
        other_root = self.base / "other"
        other_root.mkdir()
        (other_root / "main.tex").write_text(MAIN)
        other = Workspace(other_root, "other", self.base / "other-data")
        with self.assertRaises(Problem):
            other.path(self.main)
        (self.root / "linked.tex").symlink_to(other_root / "main.tex")
        self.assertNotIn("linked.tex", {x["path"] for x in self.ws.files()})
        self.proof.unlink()
        self.proof.symlink_to(other_root / "main.tex")
        with self.assertRaises(Problem):
            self.ws.read(self.ids["chap/proofs.tex"])

    def test_manual_bind(self):
        self.proof.write_bytes(self.proof.read_bytes() + b"\n\\section{Unbound}\n\\begin{proof}Unassigned.\\end{proof}")
        out = self.ws.outline(self.main)
        new = self.ws.bind(self.main, out["revision"], "L", out["unassigned_proofs"][0]["id"])
        self.assertEqual(len(new["claims"][0]["proofs"]), 1)

    def test_crash_recovery(self):
        ch = self.ws.apply(self.frozen, [self.candidate()])
        path = self.ws.journal / (ch["id"] + ".json")
        record = json.loads(path.read_text())
        record["status"] = "preparing"
        path.write_text(json.dumps(record))
        reopen = Workspace(self.root, "wid", self.base / "data")
        self.assertEqual(reopen.changes()[0]["status"], "rolled_back")
        self.assertEqual(PROOF.replace("\n", "\r\n").encode(), self.proof.read_bytes())


if __name__ == "__main__":
    unittest.main()
