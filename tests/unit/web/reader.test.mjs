import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { renderManuscript as render } from "../../../web/static/shared/reader.js";

const tex = String.raw;
const read = name => readFileSync(new URL("../../../examples/multi-file/" + name, import.meta.url), "utf8");
const ranges = html =>
  Array.from(html.matchAll(/<p data-tex-start="(\d+)" data-tex-end="(\d+)"/g), m => [Number(m[1]), Number(m[2])]);

test("example lemmas and proofs retain their mathematical direction, headings and references", () => {
  const html = render(read("sections/limits.tex"), { refs: { "lem:inner-order": "2.4", "rem:limits": "2.2" } });
  assert.match(html, /Lemma 2\.4 \(Order of the inner limits\)/);
  assert.match(html, /Remark&nbsp;<span class="paper-ref">2\.2<\/span>/);
  assert.match(html, /<msub>/);
  assert.match(html, /<mo>≤<\/mo>/);
  assert.match(html, /<mo>→<\/mo>/);
  assert.match(html, /It is clear that the sequence is bounded\./);
  assert.match(html, /<ol><li>/);
  assert.doesNotMatch(html, /class="(?:math|tex)-fallback"/);
  const original = read("sections/limits.tex");
  const proof = ranges(html)
    .map(([a, b]) => original.slice(a, b))
    .find(s => s.startsWith("Fix "));
  assert.ok(proof.endsWith(tex`Remark~\ref{rem:limits}.`));
});

test("whole file preserves its title and body while explicit inputs stay visible", () => {
  const html = render(read("main.tex"));
  assert.match(html, /Two limits of a monotone profile/);
  assert.match(html, /Translation and compactness/);
  assert.match(html, /Pólya example manuscript/);
  assert.match(html, /子文件 · sections\/limits/);
  assert.match(html, /Principles of Mathematical Analysis/);
  assert.doesNotMatch(html, /documentclass|newtheorem/);
});

test("native math typesetting supports fractions, arrays and scoped author aliases", () => {
  const preamble = tex`\newcommand{\R}{\mathbb{R}}\newcommand{\norm}[1]{\lVert#1\rVert}\newtheorem{result}{Proposition}`;
  const html = render(
    tex`\begin{result}\label{key}
Take $x\in\R$ and $\norm{x}$.
\begin{align*} a_n&=\frac{x}{2}\\ b_n&\geq x\end{align*}
\end{result}`,
    { preamble, refs: { key: "5.7" } }
  );
  assert.match(html, /Proposition 5\.7/);
  assert.match(html, /<mfrac>/);
  assert.match(html, /<mtable /);
  assert.doesNotMatch(html, /math-fallback/);
  assert.match(render(tex`$\RwithUnknownSpelling$`), /math-fallback/);
});

test("unsupported formulas and environments keep exact escaped literals and cannot inject markup", () => {
  const html = render(tex`Hello <img src=x onerror="evil">. $\NoSuchMacro{x<y}$
\begin{newenv}<script>bad</script>\end{newenv}
$\href{javascript:evil}{click}$ \input{payload}<b>`);
  assert.match(html, /class="math-fallback"/);
  assert.match(html, /\\NoSuchMacro\{x&lt;y\}/);
  assert.match(html, /<details class="paper-env-fallback">/);
  assert.match(html, /class="tex-fallback"/);
  assert.match(html, /&lt;script&gt;bad&lt;\/script&gt;/);
  assert.doesNotMatch(html, /<img\b|<script\b|<a\b|href="/i);
  assert.match(html, /子文件 · payload/);
});

test("selectable paragraph offsets refer to the original UTF-16 string including CRLF and comments", () => {
  const prefix = "% comment\r\n\\begin{document}\r\n\\begin{proof}\r\n";
  const first = "中文 🌱 e\u0301 $a_n\\le b_n$.";
  const second = "A% an invisible comment\r\nB ends with $x$.";
  const file = prefix + first + "\r\n\r\n" + second + "\r\n\\end{proof}\\end{document}";
  const html = render(file);
  assert.deepEqual(
    ranges(html).map(([a, b]) => file.slice(a, b)),
    [first, second]
  );
  assert.match(html, /AB ends with/);
  assert.doesNotMatch(html, /invisible/);
});

test("unknown refs stay identifiable, quoted code is literal, and nested list items remain distinct", () => {
  const source = tex`See \eqref{unknown} and \cite[see][p. 9]{source}. \verb|%$x$|
\begin{itemize}\item First. \begin{enumerate}\item Nested $x$.\end{enumerate}\item Last.\end{itemize}`;
  const html = render(source);
  assert.match(html, /\(unknown\)/);
  assert.match(html, /\[see source, p\. 9\]/);
  assert.match(html, /<code>%\$x\$<\/code>/);
  assert.match(html, /<ul><li>.*<ol><li>/s);
  assert.equal(html.match(/<li>/g).length, 3);
});

test("short report headings produce safe phrasing content with inline MathML", () => {
  const title = tex`Inspect $a \le b$ in Lemma~\ref{test}.

\section{Check <img src=x>}\[x^2\]
\begin{opaque}Many raw commands\end{opaque}`;
  const html = render(title, { inline: true, refs: { test: "5.7" } });
  assert.match(html, /<mo>≤<\/mo>/);
  assert.match(html, /5\.7/);
  assert.match(html, /&lt;img src=x&gt;/);
  assert.doesNotMatch(html, /<(?:article|div|section|p|h2|img|details)\b|display="block"|Many raw commands/);
});

test("operator declarations preserve upright names and starred display limits, scoped to each rendering", () => {
  const preamble = tex`\DeclareMathOperator{\rank}{rank}\DeclareMathOperator*{\argmax}{arg\,max}`;
  const source = tex`\[\rank_{x} A + \argmax_{x} x\]`;
  for (const html of [
    render(source, { preamble }),
    render(preamble + tex`\begin{document}` + source + tex`\end{document}`),
  ]) {
    assert.match(html, /<msub>.*?mathvariant="normal">rank</s);
    assert.match(html, /<munder>.*?mathvariant="normal">arg max</s);
    assert.doesNotMatch(html, /math-fallback/);
  }
  assert.match(render(source), /math-fallback/);
});

test("formula source stays collapsed and retains original delimiters, labels, comments and markup", () => {
  const source = tex`\emph{See $\undefined{a<b}% original comment
+x$.}
\begin{equation*}\label{eq:raw}\unknown{<script>}\end{equation*}`;
  const html = render(source);
  assert.equal(
    (html.match(/<button type="button" data-formula-source aria-expanded="false"[^>]*>查看原式<\/button>/g) || [])
      .length,
    2
  );
  assert.match(html, /<code class="math-fallback" hidden>\$\\undefined\{a&lt;b\}% original comment\n\+x\$<\/code>/);
  assert.match(
    html,
    /<code class="math-fallback" hidden>\\begin\{equation\*\}\\label\{eq:raw\}\\unknown\{&lt;script&gt;\}\\end\{equation\*\}<\/code>/
  );
  assert.doesNotMatch(html, /<script>/);
  const compact = render(source, { inline: true });
  assert.match(compact, /公式未排版/);
  assert.doesNotMatch(compact, /button|data-formula-source|<details|original comment|\\unknown/);
  assert.match(render(tex`Unclosed $\x`), /hidden>\$\\x<\/code>/);
});
