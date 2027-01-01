import { renderManuscript } from "../shared/reader.js";
import { escaped } from "../shared/source.js";

// These tokens are alignment anchors only. The server independently checks
// every protected TeX token before it creates a preview and again on write.
function anchors(text) {
  const pattern =
    /\\begin\s*\{(equation|align|alignat|multline|gather|flalign|eqnarray|math|displaymath|verbatim|tikzpicture)\*?\}[\s\S]*?\\end\s*\{\1\*?\}|\\\[[\s\S]*?\\\]|\\\([\s\S]*?\\\)|\$\$(?:\\.|[^$\\])*\$\$|\$(?:\\.|[^$\\])*\$|\\[a-zA-Z@]+\*?(?:\{[^{}]*\})*|\\.|%[^\r\n]*/gu;
  return [...text.matchAll(pattern)];
}

function words(text, start, end) {
  const tokens =
    /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]|[\p{L}\p{M}\p{N}]+(?:['’][\p{L}\p{M}\p{N}]+)*|[^\s]/gu;
  return Array.from(text.slice(start, end).matchAll(tokens), m => ({
    word: m[0],
    start: start + m.index,
    end: start + m.index + m[0].length,
  }));
}

// Match words within the same mathematical step. Bound the quadratic work
// for long unbroken stretches of prose and ignore changes to line wrapping.
function changes(a, b, oldRanges, newRanges) {
  let start = 0,
    n = a.length,
    m = b.length;
  while (start < n && start < m && a[start].word === b[start].word) start++;
  while (n > start && m > start && a[n - 1].word === b[m - 1].word) {
    n--;
    m--;
  }
  if (start === n && start === m) return;
  const mark = (tokens, ranges, i, end) => {
    if (end > i) ranges.push([tokens[i].start, tokens[end - 1].end]);
  };
  if ((n - start) * (m - start) > 500000 || start === n || start === m) {
    mark(a, oldRanges, start, n);
    mark(b, newRanges, start, m);
    return;
  }
  const width = m - start + 1;
  const scores = new Uint16Array((n - start + 1) * width);
  for (let i = n - 1; i >= start; i--) {
    for (let j = m - 1; j >= start; j--) {
      const k = (i - start) * width + j - start;
      scores[k] = a[i].word === b[j].word ? 1 + scores[k + width + 1] : Math.max(scores[k + width], scores[k + 1]);
    }
  }
  let i = start,
    j = start,
    left = i,
    right = j;
  while (i < n && j < m) {
    const k = (i - start) * width + j - start;
    if (a[i].word === b[j].word) {
      // Avoid scattered single-word islands inside a rewritten sentence.
      const run = i + 1 < n && j + 1 < m && a[i + 1].word === b[j + 1].word;
      if (run || i === left || j === right || a[i].word.length > 4) {
        mark(a, oldRanges, left, i);
        mark(b, newRanges, right, j);
        left = i + 1;
        right = j + 1;
      }
      i++;
      j++;
    } else if (scores[k + width] >= scores[k + 1]) i++;
    else j++;
  }
  mark(a, oldRanges, left, n);
  mark(b, newRanges, right, m);
}

export function changedWords(before, after) {
  const original = [],
    polished = [];
  if (before === after) return { original, polished };
  const a = anchors(before),
    b = anchors(after);
  let i = 0,
    j = 0;
  if (a.length === b.length && a.every((anchor, k) => anchor[0] === b[k][0])) {
    for (let k = 0; k < a.length; k++) {
      changes(words(before, i, a[k].index), words(after, j, b[k].index), original, polished);
      i = a[k].index + a[k][0].length;
      j = b[k].index + b[k][0].length;
    }
  }
  changes(words(before, i, before.length), words(after, j, after.length), original, polished);
  return { original, polished };
}

export function comparisonHTML(before, after, options = {}, highlight = true) {
  const spans = highlight ? changedWords(before, after) : { original: [], polished: [] };
  const column = (side, name, text, highlights) =>
    '<article class="draft-column ' +
    side +
    '" aria-label="' +
    escaped(name) +
    '">' +
    '<div class="draft-column-label">' +
    escaped(name) +
    "</div>" +
    (text ? renderManuscript(text, { ...options, highlights }) : '<p class="empty">此段已删除</p>') +
    "</article>";
  return (
    '<div class="draft-grid">' +
    column("original", "润色前", before, spans.original) +
    column("polished", "润色后", after, spans.polished) +
    "</div>"
  );
}

// Match the starts of successive steps across the two columns. Keep each
// display with its lead-in sentence. Never add space inside a formula.
/** @param {HTMLElement} pane */
export function watchComparisons(pane) {
  let lastWidth = -1;
  function align() {
    /** @type {Array<[Element, number]>} */
    const spaces = [];
    pane.querySelectorAll(".paper-display[data-spaced]").forEach(element => {
      if (!(element instanceof HTMLElement)) return;
      element.style.removeProperty("--step-space");
      delete element.dataset.spaced;
    });
    if (pane.hidden || pane.classList.contains("clean") || !pane.querySelector("mark")) return;
    for (const grid of pane.querySelectorAll(".draft-grid")) {
      const [left, right] = grid.children;
      if (!right || left.getBoundingClientRect().left === right.getBoundingClientRect().left) continue;
      const a = left.querySelectorAll(".paper-display");
      const b = right.querySelectorAll(".paper-display");
      if (a.length !== b.length) continue;
      let shift = 0;
      for (let i = 0; i < a.length; i++) {
        if (a[i].textContent !== b[i].textContent) break;
        const first = a[i].nextElementSibling,
          second = b[i].nextElementSibling;
        if (!first || !second) continue;
        const delta = first.getBoundingClientRect().top - second.getBoundingClientRect().top + shift;
        if (Math.abs(delta) < 2) continue;
        // A heavily shortened proof should never acquire a page of empty space.
        const distance = Math.min(Math.abs(delta), 144);
        spaces.push([delta > 0 ? b[i] : a[i], distance]);
        shift -= Math.sign(delta) * distance;
      }
    }
    for (const [block, distance] of spaces) {
      if (!(block instanceof HTMLElement)) continue;
      block.dataset.spaced = "";
      block.style.setProperty("--step-space", distance + "px");
    }
  }
  new ResizeObserver(() => {
    if (lastWidth !== pane.clientWidth) {
      lastWidth = pane.clientWidth;
      align();
    }
  }).observe(pane);
  new MutationObserver(align).observe(pane, { childList: true, attributes: true, attributeFilter: ["class"] });
  document.fonts.ready.then(align);
}
