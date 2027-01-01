// Read-only projection of literal manuscript fragments. All dynamic text passes through
// escaping or KaTeX's untrusted MathML renderer. Source offsets and writes live elsewhere.
import katex from "../vendor/katex.js";
import { escaped } from "./source.js";

const headings = {
  part: "h2",
  chapter: "h2",
  section: "h2",
  subsection: "h3",
  subsubsection: "h4",
  paragraph: "h4",
  subparagraph: "h4",
};
const environments = Object.assign(Object.create(null), {
  theorem: "Theorem",
  thm: "Theorem",
  lemma: "Lemma",
  lem: "Lemma",
  proposition: "Proposition",
  prop: "Proposition",
  corollary: "Corollary",
  cor: "Corollary",
  definition: "Definition",
  defn: "Definition",
  assumption: "Assumption",
  hyp: "Hypothesis",
  hypothesis: "Hypothesis",
  remark: "Remark",
  rem: "Remark",
  example: "Example",
  claim: "Claim",
  conjecture: "Conjecture",
  notation: "Notation",
  proof: "Proof",
});
const formats = {
  emph: "em",
  textit: "em",
  textbf: "strong",
  texttt: "code",
  textrm: "span",
  textsf: "span",
  textnormal: "span",
  mbox: "span",
  underline: "u",
};
const simpleCommands = Object.assign(Object.create(null), {
  "%": "%",
  "&": "&amp;",
  "#": "#",
  $: "$",
  _: "_",
  "{": "{",
  "}": "}",
  LaTeX: "LaTeX",
  TeX: "TeX",
  and: " · ",
  textendash: "–",
  textemdash: "—",
  ldots: "…",
  dots: "…",
  textbackslash: "&#92;",
  textasciitilde: "~",
  quad: "　",
  qquad: "　　",
  " ": " ",
  ",": " ",
  ";": " ",
  ":": " ",
  "!": "",
  "/": "",
  "\\": "<br>",
});
const accents = { "'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303" };
const displayEnvs = new Set([
  "equation",
  "displaymath",
  "align",
  "alignat",
  "gather",
  "multline",
  "flalign",
  "eqnarray",
  "math",
]);
const referenceCommands = new Set(["ref", "eqref", "pageref", "autoref", "cref", "Cref"]);
const citeCommands = new Set(["cite", "citep", "citet", "parencite", "textcite", "autocite"]);
const skipLayout = new Set(["noindent", "newpage", "clearpage", "smallskip", "medskip", "bigskip", "qedhere"]);
const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);

function fallback(raw) {
  return `<code class="tex-fallback" title="未展开的 LaTeX，请以编译 PDF 为准">${escaped(raw)}</code>`;
}

function environmentFallback(raw, env) {
  return `<details class="paper-env-fallback"><summary>${escaped(env)} · 查看未排版的原文</summary><pre>${fallback(raw)}</pre></details>`;
}

function stripComments(tex) {
  // Keep a compact map to the input's UTF-16 offsets when TeX comments eat newlines.
  const gaps = [];
  let removed = 0;
  const source = tex.replace(
    /\\verb\*?([^\s\w])[^\n]*?\1|\\begin\{verbatim\*?\}[\s\S]*?\\end\{verbatim\*?\}|\\[\s\S]|%[^\r\n]*(?:\r?\n|\r|$)/g,
    (part, _delimiter, offset) => {
      if (part[0] !== "%") return part;
      gaps.push({ at: offset - removed, removed: removed + part.length });
      removed += part.length;
      return "";
    }
  );
  function original(pos, start) {
    let left = 0,
      right = gaps.length;
    while (left < right) {
      const mid = (left + right) >>> 1;
      if (gaps[mid].at < pos || (start && gaps[mid].at === pos)) left = mid + 1;
      else right = mid;
    }
    return pos + (left ? gaps[left - 1].removed : 0);
  }
  return { source, original };
}

function argument(s, offset, open = "{") {
  let i = offset;
  while (i < s.length && /\s/.test(s[i])) i++;
  if (s[i] !== open) return null;
  const start = ++i,
    close = open === "{" ? "}" : "]";
  let depth = 1,
    braces = 0;
  for (; i < s.length; i++) {
    if (s[i] === "\\") {
      i++;
      continue;
    }
    if (open === "[") {
      if (s[i] === "{") {
        braces++;
        continue;
      }
      if (s[i] === "}" && braces) {
        braces--;
        continue;
      }
      if (braces) continue;
    }
    if (s[i] === open) depth++;
    if (s[i] === close && --depth === 0) return { value: s.slice(start, i), end: i + 1 };
  }
  return null;
}

function findDelimiter(s, delimiter, start) {
  let i = start;
  while ((i = s.indexOf(delimiter, i)) !== -1) {
    let j = i;
    while (j > start && s[j - 1] === "\\") j--;
    if ((i - j) % 2 === 0) return i;
    i += delimiter.length;
  }
  return -1;
}

function endEnvironment(s, env, start) {
  // TeX allows nested list/quote environments with the same name.
  const tags = /\\(begin|end)\s*\{([^{}]+)\}/g;
  tags.lastIndex = start;
  let m,
    depth = 1;
  while ((m = tags.exec(s))) {
    if (m[2] !== env) continue;
    if (m[1] === "begin") depth++;
    else if (--depth === 0) return { start: m.index, end: tags.lastIndex };
  }
  return null;
}

function prose(text) {
  return escaped(text)
    .replace(/~/g, "&nbsp;")
    .replace(/``/g, "“")
    .replace(/&#39;&#39;/g, "”")
    .replace(/---/g, "—")
    .replace(/--/g, "–");
}

// Mark only literal prose. Offsets belong to the original, unescaped TeX
// selection. Never splice a tag into TeX, a MathML element or an HTML entity.
function markedProse(text, offset, ranges) {
  let lo = 0,
    hi = ranges.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (ranges[mid][1] <= offset) lo = mid + 1;
    else hi = mid;
  }
  let html = "",
    pos = 0;
  for (let i = lo; i < ranges.length && ranges[i][0] < offset + text.length; i++) {
    const a = Math.max(0, ranges[i][0] - offset);
    const b = Math.min(text.length, ranges[i][1] - offset);
    html += prose(text.slice(pos, a));
    const part = prose(text.slice(a, b));
    html += part.trim() ? "<mark>" + part + "</mark>" : part;
    pos = b;
  }
  return html + prose(text.slice(pos));
}

function renderFormula(source, display, macros, onFallback) {
  if (source.length > 16000) return onFallback();
  try {
    let refused = false;
    const math = katex.renderToString(source, {
      output: "mathml",
      displayMode: display,
      trust: () => {
        refused = true;
        return false;
      },
      strict: "error",
      throwOnError: true,
      maxExpand: 600,
      maxSize: 30,
      macros: { ...macros },
    });
    return refused ? onFallback() : math;
  } catch {
    return onFallback();
  }
}

function listParts(body) {
  const pattern = /\\(?:begin\s*\{[^{}]*\}|end\s*\{[^{}]*\}|item\b|[\s\S])/g;
  const starts = [];
  let m,
    nesting = 0;
  while ((m = pattern.exec(body))) {
    if (m[0].startsWith("\\begin")) nesting++;
    else if (m[0].startsWith("\\end")) nesting = Math.max(0, nesting - 1);
    else if (!nesting && m[0] === "\\item") starts.push(m.index);
  }
  return starts;
}

/** Render literal LaTeX as readable local HTML, using only literal structure and locally scoped math macros. */
export function renderManuscript(tex, { refs = {}, preamble = "", inline = false, highlights = [] } = {}) {
  const input = String(tex ?? "");
  const cleaned = stripComments(input);
  const compact = inline;
  let source = cleaned.source;
  const documentStart = /\\begin\s*\{document\}/.exec(source);
  const bodyOffset = documentStart ? documentStart.index + documentStart[0].length : 0;
  const declarations = stripComments(preamble).source + "\n" + source.slice(0, bodyOffset);
  const macros = Object.create(null);
  const definition =
    /\\(newcommand|renewcommand|providecommand|DeclareMathOperator)(\*)?\s*(?:\{\s*(\\[A-Za-z]+)\s*\}|(\\[A-Za-z]+))\s*(?:\[[0-9]\]\s*)?/g;
  for (const m of declarations.matchAll(definition)) {
    const value = argument(declarations, m.index + m[0].length);
    if (value)
      macros[m[3] || m[4]] =
        m[1] === "DeclareMathOperator" ? `\\operatorname${m[2] || ""}{${value.value}}` : value.value;
  }
  const aliases = Object.assign(Object.create(null), environments);
  const metadata = { title: "", author: "", date: "" };
  for (const m of declarations.matchAll(/\\(title|author|date)\b/g)) {
    const arg = argument(declarations, m.index + m[0].length);
    if (arg) metadata[m[1]] = arg.value;
  }
  for (const m of declarations.matchAll(/\\newtheorem\*?\s*\{([\w*-]+)\}(?:\s*\[[^\]]*\])?\s*\{([^{}]+)\}/g))
    aliases[m[1]] = m[2];
  source = source.slice(bodyOffset);
  source = source.split(/\\end\s*\{document\}/, 1)[0];

  function render(s, inline = false, depth = 0, origin = null) {
    if (depth > 36) return fallback(s);
    const blocks = [],
      words = [];
    let i = 0,
      start = 0,
      first = null,
      last = 0;
    function emit(html) {
      words.push(html);
      if (html.trim()) {
        if (first === null) first = start;
        last = i;
      }
    }
    const inside = (fragment, from = null) =>
      render(fragment, true, depth + 1, from !== null && origin !== null ? origin + from : null);
    const insideArgument = (arg, base = 0) => inside(arg.value, base + arg.end - arg.value.length - 1);
    const flow = (fragment, from = null) =>
      render(fragment, false, depth + 1, from !== null && origin !== null ? origin + from : null);
    function flush() {
      const contents = words.join("").trim();
      if (contents) {
        let span = "";
        if (!inline && origin !== null && first !== null) {
          const text = s.slice(first, last);
          const a = cleaned.original(origin + first + text.length - text.trimStart().length, true);
          const b = cleaned.original(origin + first + text.trimEnd().length, false);
          if (a < b) span = ` data-tex-start="${a}" data-tex-end="${b}"`;
        }
        blocks.push(inline ? contents : `<p${span}>${contents}</p>`);
      }
      first = null;
      words.length = 0;
    }
    function block(html) {
      flush();
      blocks.push(html);
    }
    function unavailableFormula(from, to) {
      if (compact) return '<span class="math-fallback">公式未排版</span>';
      const raw =
        origin === null
          ? s.slice(from, to)
          : input.slice(cleaned.original(origin + from, true), cleaned.original(origin + to, false));
      return (
        '<span class="paper-formula-source"><button type="button" data-formula-source aria-expanded="false" title="此公式未排版，点击查看原式">查看原式</button>' +
        '<code class="math-fallback" hidden>' +
        escaped(raw) +
        "</code></span>"
      );
    }
    function take(open = "{") {
      const arg = argument(s, i, open);
      if (arg) i = arg.end;
      return arg;
    }
    // A sticky scanner consumes a run of ordinary prose in one step. Each fallback
    // saves the original spelling if interpretation would require macro expansion.
    const scan = /\r?\n[ \t]*(?:\r?\n[ \t]*)+|\\([A-Za-z@]+\*?|[\s\S])|\$\$?|[^\\$\r\n]+|[\s\S]/gy;
    for (let match; i < s.length; ) {
      scan.lastIndex = i;
      match = scan.exec(s);
      start = i;
      const token = match[0],
        name = match[1];
      i = scan.lastIndex;
      if (token.startsWith("$") || name === "(" || name === "[") {
        const delimiter = name === "(" ? "\\)" : name === "[" ? "\\]" : token;
        const end = findDelimiter(s, delimiter, i);
        if (end < 0) {
          i = s.length;
          emit(unavailableFormula(start, i));
          break;
        }
        const display = token === "$$" || name === "[";
        const html = renderFormula(s.slice(i, end), display, macros, () =>
          unavailableFormula(start, end + delimiter.length)
        );
        i = end + delimiter.length;
        if (display && !inline) block(`<div class="paper-display">${html}</div>`);
        else emit(html);
      } else if (!name) {
        if (/^\r?\n[^\S\n]*\n/.test(token)) {
          if (inline) emit(" ");
          else flush();
        } else if (highlights.length && origin !== null) {
          emit(markedProse(token, cleaned.original(origin + start, true), highlights));
        } else emit(prose(token));
      } else if (name === "begin") {
        const arg = take();
        const env = arg?.value;
        const end = arg && endEnvironment(s, env, i);
        if (!end) {
          if (env && displayEnvs.has(env.replace(/\*$/, ""))) {
            i = s.length;
            emit(unavailableFormula(start, i));
          } else emit(fallback(s.slice(start, i)));
          continue;
        }
        const bodyStart = i,
          body = s.slice(i, end.start);
        i = end.end;
        const kind = env.replace(/\*$/, "");
        if (displayEnvs.has(kind)) {
          const prepared = body.replace(/\\label\s*\{[^{}]*\}/g, "");
          const wrapped = ["align", "alignat", "gather", "multline", "flalign", "eqnarray"].includes(kind);
          const math = wrapped ? `\\begin{${env}}${prepared}\\end{${env}}` : prepared;
          const html = renderFormula(math, kind !== "math", macros, () => unavailableFormula(start, i));
          if (kind === "math" || inline) emit(html);
          else block(`<div class="paper-display">${html}</div>`);
        } else if (own(aliases, kind)) {
          const subtitle = argument(body, 0, "[");
          const label = body.match(/^\s*(?:\[[\s\S]*?\]\s*)?\\label\s*\{([^{}]+)\}/)?.[1];
          const number = label && own(refs, label) ? " " + escaped(refs[label]) : "";
          const nameText = escaped(aliases[kind]) + number;
          const subtitleText = subtitle && insideArgument(subtitle, bodyStart);
          const titleText = subtitle
            ? kind === "proof"
              ? subtitleText
              : nameText + " (" + subtitleText + ")"
            : nameText;
          block(
            `<section class="${kind === "proof" ? "paper-proof" : "paper-theorem"}"><h4 class="paper-env-title">${titleText}</h4>${flow(body.slice(subtitle?.end ?? 0), bodyStart + (subtitle?.end ?? 0))}</section>`
          );
        } else if (["enumerate", "itemize", "description"].includes(kind)) {
          const list = listParts(body),
            tag = kind === "enumerate" ? "ol" : "ul";
          const rows = list.map((at, n) => {
            const item = body.slice(at + 5, list[n + 1]);
            const label = argument(item, 0, "[");
            return `<li>${label ? "<strong>" + insideArgument(label, bodyStart + at + 5) + "</strong> " : ""}${flow(item.slice(label?.end ?? 0), bodyStart + at + 5 + (label?.end ?? 0))}</li>`;
          });
          block(flow(body.slice(0, list[0]), bodyStart) + (rows.length ? `<${tag}>${rows.join("")}</${tag}>` : ""));
        } else if (kind === "verbatim") block(`<pre>${escaped(body)}</pre>`);
        else if (kind === "abstract") block("<h3>Abstract</h3>" + flow(body, bodyStart));
        else if (["center", "flushleft", "flushright"].includes(kind)) block(flow(body, bodyStart));
        else if (kind === "quote" || kind === "quotation") block(`<blockquote>${flow(body, bodyStart)}</blockquote>`);
        else if (kind === "thebibliography") {
          const width = argument(body, 0);
          block("<h3>References</h3>" + flow(body.slice(width?.end ?? 0), bodyStart + (width?.end ?? 0)));
        } else if (kind !== "comment") block(environmentFallback(s.slice(start, i), env));
      } else if (own(headings, name.replace(/\*$/, ""))) {
        take("[");
        const heading = take(),
          tag = headings[name.replace(/\*$/, "")];
        if (heading) block(`<${tag}>${insideArgument(heading)}</${tag}>`);
        else emit(fallback(s.slice(start, i)));
      } else if (own(formats, name)) {
        const arg = take(),
          tag = formats[name];
        emit(arg ? `<${tag}>${insideArgument(arg)}</${tag}>` : fallback(token));
      } else if (name === "verb" || name === "verb*") {
        const end = s.indexOf(s[i], i + 1);
        if (end >= i && !/[\r\n]/.test(s.slice(i, end))) {
          const literal = s.slice(i + 1, end);
          i = end + 1;
          emit("<code>" + escaped(literal) + "</code>");
        } else emit(fallback(token));
      } else if (name === "label") {
        if (!take()) emit(fallback(token));
      } else if (referenceCommands.has(name) || citeCommands.has(name)) {
        const notes = [];
        for (let j = 0; j < 2; j++) {
          const note = take("[");
          if (note) notes.push(insideArgument(note));
        }
        const arg = take();
        if (!arg) {
          emit(fallback(token));
          continue;
        }
        const text = arg.value
          .split(",")
          .map(key => {
            key = key.trim();
            return escaped(name !== "pageref" && own(refs, key) ? refs[key] : key);
          })
          .join(", ");
        if (citeCommands.has(name)) {
          const citation =
            notes.length === 2 ? notes[0] + " " + text + ", " + notes[1] : notes.length ? text + ", " + notes[0] : text;
          emit(`<span class="paper-citation">[${citation}]</span>`);
        } else emit(`<span class="paper-ref">${name === "eqref" ? "(" + text + ")" : text}</span>`);
      } else if (["input", "include"].includes(name)) {
        const arg = take();
        if (arg) block(`<p class="paper-include">子文件 · ${escaped(arg.value)}</p>`);
        else emit(fallback(token));
      } else if (name === "bibitem") {
        const short = take("["),
          key = take();
        flush();
        emit(key ? `<strong>[${escaped(short?.value ?? key.value)}]</strong> ` : fallback(token));
      } else if (name === "maketitle" && metadata.title) {
        const byline = [metadata.author, metadata.date]
          .filter(Boolean)
          .map(value => '<p class="paper-byline">' + inside(value) + "</p>")
          .join("");
        block("<h2>" + inside(metadata.title) + "</h2>" + byline);
      } else if (name === "par") flush();
      else if (own(simpleCommands, name)) emit(simpleCommands[name]);
      else if (own(accents, name)) {
        const arg = take();
        const letter = arg?.value ?? s[i] ?? "";
        if (!arg && letter) i++;
        emit(/^[a-zA-Z]$/.test(letter) ? escaped((letter + accents[name]).normalize()) : fallback(s.slice(start, i)));
      } else if (!skipLayout.has(name)) {
        // Do not guess user macros or run resource/link commands in manuscript input.
        while (take("[") || take()) {
          /* preserve literal arguments together */
        }
        emit(fallback(s.slice(start, i)));
      }
    }
    flush();
    return blocks.join(inline ? " " : "");
  }
  if (inline) {
    // Labels accept phrasing content only. The renderer emits these structural tags;
    // literal manuscript markup is already escaped, including MathML annotations.
    return render(source, true, 0, bodyOffset)
      .replace(
        /<details class="paper-env-fallback"><summary>([\s\S]*?) · 查看未排版的原文<\/summary>[\s\S]*?<\/details>/g,
        '<span class="tex-fallback">$1</span>'
      )
      .replace(/<(?:article|section|h[2-4]|p|li|ul|ol|pre|blockquote|div)\b[^>]*>/g, "<span>")
      .replace(/<\/(?:article|section|h[2-4]|p|li|ul|ol|pre|blockquote|div)>/g, "</span> ")
      .replace(/ display="block"/g, ' display="inline"')
      .trim();
  }
  return `<article class="paper-prose">${render(source, false, 0, bodyOffset)}</article>`;
}
