import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { changedWords, comparisonHTML } from "../../../web/static/editor/comparison.js";

const read = name => readFileSync(new URL("../../../" + name, import.meta.url), "utf8");
const math = markup => markup.match(/<math\b[\s\S]*?<\/math>/g) || [];

test("the two Dini proofs contain identical, fully typeset formulas", () => {
  const before = read("examples/dini/main.tex").match(/\\begin\{proof\}[\s\S]*?\\end\{proof\}/)[0];
  const after = read("examples/dini/after.tex").trim();
  const html = comparisonHTML(before, after);
  assert.equal((html.match(/class="draft-column /g) || []).length, 2);
  assert.match(html, /aria-label="润色前"/);
  assert.match(html, /aria-label="润色后"/);
  assert.match(html, /<mark>We will now proceed/);
  assert.match(html, /single index/);
  assert.doesNotMatch(html, /fallback|severity|复核|建议|问题/);
  const formulas = math(html);
  assert.equal(formulas.length, 50);
  assert.deepEqual(formulas.slice(0, 25), formulas.slice(25));
  assert.ok(formulas.every(f => !f.includes("<mark>")));
  const clean = comparisonHTML(before, after, {}, false);
  assert.doesNotMatch(clean, /<mark>/);
  assert.equal(clean, html.replace(/<\/?mark>/g, ""));
});

test("marks are limited to changed words on each side of a formula", () => {
  const before = "Let $x$ be small. The bound follows.";
  const after = "Take $x$ small. The bound follows.";
  const { original, polished } = changedWords(before, after);
  assert.deepEqual(
    original.map(([a, b]) => before.slice(a, b)),
    ["Let", "be"]
  );
  assert.deepEqual(
    polished.map(([a, b]) => after.slice(a, b)),
    ["Take"]
  );
  assert.deepEqual(changedWords("The same\nwords.", "The same words."), { original: [], polished: [] });
});

test("source offsets survive comments, Unicode and an unchanged reference", () => {
  const before = "由定理~\\ref{t} 可知。\r\n% do not show\r\n旧论证。";
  const after = before.replace("旧", "新");
  const html = comparisonHTML(before, after, { refs: { t: "2.1" } });
  assert.match(html, /<mark>旧<\/mark>论证/);
  assert.match(html, /<mark>新<\/mark>论证/);
  assert.doesNotMatch(html, /do not show|<mark>2.1/);
  assert.equal((html.match(/2\.1/g) || []).length, 2);
});

test("markup and links from a manuscript never become executable on either side", () => {
  const html = comparisonHTML("<script>x()</script> $x$.", "<img src=x onerror=y> $x$.");
  assert.doesNotMatch(html, /<script|<img|<a\b/i);
  assert.match(html, /&lt;/);
  assert.equal(math(html).length, 2);
});

test("long paragraphs use bounded work and keep common endpoints clean", () => {
  const a = "Begin " + "old ".repeat(2000) + "end.";
  const b = "Begin " + "new ".repeat(2000) + "end.";
  const { original, polished } = changedWords(a, b);
  assert.deepEqual(original, [[6, a.length - 5]]);
  assert.deepEqual(polished, [[6, b.length - 5]]);
});

test("the active app has no issue panel or review form", () => {
  const html = read("web/static/index.html");
  assert.doesNotMatch(html, /id="(?:review|results|web-search|verification|issue-reply-text)"/);
  assert.match(html, /id="draft-pane"/);
  assert.match(html, /id="start"[^>]+>一键润色/);
});
