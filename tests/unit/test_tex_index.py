"""Check indexing of multi-file TeX manuscripts."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from polya.manuscript.tex_index import index


class IndexTests(unittest.TestCase):
    def scan(self, src, **children):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "main.tex"
            path.write_text(src, encoding="utf-8")
            for name, content in children.items():
                file = path.parent / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(content, encoding="utf-8")
            result = index(path)
            json.dumps(result)
            return result

    def test_parts_and_inputs(self):
        result = self.scan(
            r"""
% \begin{lemma}\label{ignore}\end{lemma}
\begin{thm}[Title]\label{T}
  \begin{enumerate}\item\label{part:a}a\end{enumerate}
\end{thm}
\input{chap/one}
\begin{proof}[Proof of Theorem~\ref{T}\ref{part:a}]
  \ref{L} \cite[see][p.~9]{A, B} % \cite{comment}
\end{proof}
\include{two.tex}
""",
            **{
                "chap/one.tex": r"""
\begin{lem}\label{L}90\% \cite{A}\end{lem} % note
\begin{proof}ok\end{proof}
""",
                "two.tex": r"""\begin{proof}[Proof of \ref{T} (ii)]\cite{B,C}\end{proof}""",
            },
        )
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["files"], ["main.tex", "chap/one.tex", "two.tex"])
        claims = result["claims"]
        self.assertEqual(list(claims), ["T", "L"])
        self.assertEqual(claims["L"]["file"], "chap/one.tex")
        self.assertEqual(claims["L"]["line"], 2)
        self.assertEqual(claims["L"]["cites"], ["A"])
        self.assertEqual(len(claims["T"]["proofs"]), 2)
        self.assertEqual(claims["T"]["refs"], ["L"])
        self.assertEqual(claims["T"]["cites"], ["A", "B", "C"])

    def test_no_proof_theft(self):
        result = self.scan(r"""
\begin{prop}\label{P}Given above.\end{prop}
\begin{cor}\label{C}Corollary.\end{cor}
\begin{proof}For C.\end{proof}
\begin{lemma}\begin{equation}\label{eq:x}x\end{equation}\end{lemma}
\begin{proof}Not for P or C.\end{proof}
\begin{proof}[Proof of \ref{P} and \ref{C}]Ambiguous.\end{proof}
\begin{theorem}\label{T}Statement.\end{theorem}
\section{Later}
\begin{proof}Not obviously for T.\end{proof}
""")
        claims = result["claims"]
        self.assertEqual(list(claims), ["P", "C", "T"])
        self.assertEqual([len(claims[k]["proofs"]) for k in claims], [0, 1, 0])
        self.assertEqual(sum("unassigned proof" in w for w in result["warnings"]), 3)
        self.assertTrue(any("ambiguous label" in w for w in result["warnings"]))

    def test_unsafe_and_cyclic_inputs(self):
        result = self.scan(r"\input{main}\input{../escape}\input{missing}")
        self.assertEqual(len(result["warnings"]), 3)
        self.assertEqual(result["files"], ["main.tex"])


if __name__ == "__main__":
    unittest.main()
