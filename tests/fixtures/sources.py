"""Synthetic bibliography, TeX references and evidence ranges."""

import json

from tests.fixtures.research import FACT

INDEX = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
 <entry><id>http://arxiv.org/abs/0000.00001v2</id>
  <title>Synthetic Note</title><updated>2020-01-01T00:00:00Z</updated>
  <author><name>A. Example</name></author>
  <link rel="related" href="https://example.org/untrusted"/>
 </entry>
</feed>"""
CROSSREF = json.dumps(
    dict(
        message=dict(
            items=[
                dict(
                    title=["Synthetic Note"],
                    author=[{"family": "Example", "given": "A."}],
                    DOI="10.0000/not-real",
                    issued={"date-parts": [[2020]]},
                ),
                dict(DOI="10.0000/absent"),
            ]
        )
    )
).encode()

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
BALANCE_TEX = "\n".join(
    [
        "Synthetic Note",
        "A. Example, 2020, version 1",
        r"\begin{proposition}\label{prop:balance}",
        _BASE,
        _PAIR,
        r"\end{enumerate}",
        r"\end{proposition}",
        r"\begin{proof}",
        _PROOF,
        r"\end{proof}",
    ]
)
BALANCE_FINDINGS = [
    dict(
        FACT,
        page="text:1",
        locator=locator,
        quote=quote,
        hypotheses="positive s and eta",
        conclusion="The midpoint is s.",
        proof_steps="Average the endpoints.",
        mapping="Use the given interval.",
    )
    for locator, quote in [
        ("prop:balance，part:base", _BASE),
        ("prop:balance，part:low 与 part:high", _PAIR),
        (r"prop:balance 证明中的 u_\eta^- 与 u_\eta^+", _PROOF),
    ]
]
