"""Literal LaTeX index with reversible UTF-8 source locations, without running TeX."""

import bisect
import hashlib
import json
import os
import re
from collections import defaultdict
from pathlib import Path

from polya.manuscript.tex_index import CITE, INPUT, KINDS, LABEL, REF, keys

KINDS = dict(
    KINDS,
    definition="definition",
    defn="definition",
    assumption="assumption",
    notation="notation",
    hyp="assumption",
    hypothesis="assumption",
    remark="remark",
    rem="remark",
    proposition="proposition",
    propn="proposition",
)
DECL = re.compile(r"\\newtheorem\*?\s*\{([^{}]+)\}(?:\s*\[[^\]]+\])?\s*\{([^{}]+)\}")
ENV = re.compile(r"\\(begin|end)\s*\{([^{}]+)\}")
SECTION = re.compile(r"\\(part|chapter|section|subsection|subsubsection)\*?\s*(?:\[[^\]]*\]\s*)?\{([^{}]+)\}")
BIB = re.compile(r"\\(?:bibliography|addbibresource)(?:\[[^\]]*\])?\s*\{([^{}]+)\}")
BIBITEM = re.compile(r"\\bibitem\s*(?:\[[^\]]*\]\s*)?\{([^{}]+)\}")
ITEM_LABEL = re.compile(r"\\item\b\s*(?:\[[^\]]*\]\s*)?" + LABEL.pattern)
PACKAGE = re.compile(
    r"\\(documentclass|LoadClass(?:WithOptions)?|usepackage|RequirePackage(?:WithOptions)?)"
    r"\s*(?:\[[^\]]*\]\s*)?\{([^{}]+)\}"
)
ENTRY = re.compile(r"^\s*@(?!(?:comment|preamble|string)\b)[\w-]+\s*[({]\s*([^\s,{}]+)\s*,", re.I | re.M)
DISPLAY = {"equation", "align", "gather", "multline", "alignat", "flalign", "eqnarray"}
MATH_REGION = re.compile(
    r"(?<!\\)\$\$(?P<dollars>.*?)\$\$|(?<!\\)\$(?P<inline>(?:\\.|[^\\$])*)\$"
    r"|\\\((?P<paren>.*?)\\\)|\\\[(?P<bracket>.*?)\\\]"
    r"|\\begin\s*\{(?P<env>(?:equation|alignat|align|gather|multline|flalign|eqnarray|displaymath|math)\*?)\}"
    r"(?P<display>.*?)\\end\s*\{(?P=env)\}",
    re.S,
)
MATH_NAME = (
    r"(?:\\(?:mathcal|mathscr|mathbb|mathbf|mathfrak)\s*\{[A-Za-z]\}"
    r"|\\[A-Za-z]+|[A-Za-z])(?:\s*_\s*(?:\{[^{}\s]{1,32}\}|\\[A-Za-z]+|[A-Za-z0-9+-]))?"
)
SYMBOL = re.compile(MATH_NAME)
# Require a simple left-hand side, not the trailing variable of an expression
# (for example the y in an integral ending in dy := ...).
DEFINES = re.compile(
    r"(?:^|[,;]|\\(?:quad|qquad)\b|\\\\)\s*("
    + MATH_NAME
    + r")(?:\s*\([^()]*\))?\s*&?\s*(?::=|\\(?:coloneqq|colonequals|triangleq)\b)"
)
MATH_FORMAT = {
    r"\mathrm",
    r"\text",
    r"\operatorname",
    r"\left",
    r"\right",
    r"\begin",
    r"\end",
    r"\frac",
    r"\displaystyle",
    r"\boldsymbol",
    r"\overline",
    r"\underline",
    r"\int",
    r"\sum",
    r"\prod",
    r"\lim",
    r"\inf",
    r"\sup",
}
LISTS = {"enumerate", "itemize", "description"}
LIST_TOKEN = re.compile(ENV.pattern + r"|\\item\b|" + LABEL.pattern)
PAR_BREAK = re.compile(r"(?:\r?\n[ \t]*){2,}|\\par\b|(?=\\(?:sub)?paragraph\*?\s*[\[{])")


def math_regions(text):
    for m in MATH_REGION.finditer(text):
        value = next(m[k] for k in ("inline", "paren", "bracket", "dollars", "display") if m[k] is not None)
        yield m.start(), m.end(), value


def _math_name(name):
    return re.sub(r"_\{(\\[A-Za-z]+|[^{}])\}", r"_\1", re.sub(r"\s+", "", name))


def math_symbols(text):
    """Literal math identifiers used by a passage, in the spelling used by the definition index."""
    return {_math_name(m[0]) for _, _, value in math_regions(masked(text)) for m in SYMBOL.finditer(value)}


def defined_symbols(text):
    names = set()
    for start, end, value in math_regions(text):
        names.update(_math_name(m[1]) for m in DEFINES.finditer(value))
        before, after = text[max(0, start - 65) : start], text[end : end + 65]
        introduced = (
            re.search(r"\b(?:denote(?:d)?\s+by|write|define|set)\s*$", before, re.I)
            or (re.search(r"\blet\s*$", before, re.I) and re.match(r"\s*(?:be|denote|stand\s+for)\b", after, re.I))
            or re.match(r"\s*(?:denotes|stands\s+for|is\s+defined\s+(?:as|by))\b", after, re.I)
        )
        first = SYMBOL.match(value.lstrip())
        if introduced and first and first[0] not in MATH_FORMAT:
            names.add(_math_name(first[0]))
    return sorted(names)


def context_passages(body, spans, headings, sections, blocks, aliases, start, known_labels):
    """Index bounded, read-only context separately from the selectable theorem/proof ranges."""
    passages = []
    heading_starts = [h.start() for h in headings]

    def add(a, b, kind, labels=None):
        while a < b and body[a].isspace():
            a += 1
        while b > a and body[b - 1].isspace():
            b -= 1
        if a >= b:
            return
        value = body[a:b]
        if not LABEL.sub("", value).strip():
            return
        section = bisect.bisect_right(heading_starts, a) - 1
        if labels is None:
            labels = [label for label in keys(LABEL, value) if label not in known_labels]
        passages.append(
            (
                a,
                dict(
                    kind=kind,
                    section_id=sections[section]["id"] if section >= 0 else "",
                    labels=labels,
                    symbols=defined_symbols(value),
                    ranges=spans(a, b, next(iter(labels), kind), kind),
                ),
            )
        )

    def prose(a, b):
        for gap in PAR_BREAK.finditer(body, a, b):
            add(a, gap.start(), "prose")
            a = gap.end()
        add(a, b, "prose")

    def outside_claims(a, b):
        # Track nesting so a sibling item or an equation's label never belongs to this item.
        stack, lists = [], []
        for m in LIST_TOKEN.finditer(body, a, b):
            action, name, label = m.groups()
            if action == "begin":
                stack.append(name)
                if name in LISTS:
                    if not lists:
                        prose(a, m.start())
                    lists.append([None, []])
            elif action == "end" and stack and stack[-1] == name:
                stack.pop()
                if name in LISTS:
                    item, labels = lists.pop()
                    if item is not None:
                        add(item, m.start(), "item", labels)
                    if not lists:
                        a = m.end()
            elif lists and stack[-1] in LISTS:
                item, labels = lists[-1]
                if m[0] == r"\item":
                    if item is not None:
                        add(item, m.start(), "item", labels)
                    lists[-1] = [m.start(), []]
                elif label and item is not None:
                    labels.append(label.strip())
        if not lists:
            prose(a, b)

    # Statements which introduce definitions/assumptions may be consulted; other
    # theorem and proof bodies are never included as surrounding prose.
    cuts = [(h.start(), h.end(), None) for h in headings]
    for begin, close in blocks:
        kind = aliases.get(begin[2])
        cuts.append((begin.start(), close.end(), kind if kind in ("definition", "assumption", "notation") else None))
    for m in re.finditer(r"\\begin\s*\{(thebibliography|figure\*?|table\*?)\}.*?\\end\s*\{\1\}", body, re.S):
        cuts.append((m.start(), m.end(), None))
    cursor = start
    for a, b, kind in sorted(cuts, key=lambda c: (c[0], -c[1])):
        if a < cursor:
            continue
        outside_claims(cursor, a)
        if kind:
            add(a, b, kind, keys(LABEL, body[a:b]))
        cursor = b
    outside_claims(cursor, len(body))
    return [p for _, p in sorted(passages, key=lambda entry: entry[0])]


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(value).hexdigest()


def masked(source):
    """Blank comments and literal environments while preserving offsets and newlines."""

    def blank(match):
        return re.sub(r"[^\r\n]", " ", match[0])

    # A literal percent follows an odd number of backslashes.
    source = re.sub(r"(?<!\\)((?:\\\\)*)%[^\r\n]*", lambda m: m[1] + " " * (len(m[0]) - len(m[1])), source)
    return re.sub(r"\\begin\{(comment|verbatim\*?|lstlisting|minted)\}.*?\\end\{\1\}", blank, source, flags=re.S)


class Source:
    def __init__(self, item, data):
        self.item = item
        self.text = data.decode("utf-8")
        self.mask = masked(self.text)
        self.revision = digest(data)
        self.lines = [0] + [m.end() for m in re.finditer("\n", self.text)]
        self.byte_lines = [0]
        for a, b in zip(self.lines, self.lines[1:]):
            self.byte_lines.append(self.byte_lines[-1] + len(self.text[a:b].encode()))

    def byte(self, char):
        line = bisect.bisect_right(self.lines, char) - 1
        return self.byte_lines[line] + len(self.text[self.lines[line] : char].encode())

    def span(self, a, b, title, kind):
        item = self.item
        start, end = self.byte(a), self.byte(b)
        fingerprint = digest([item["id"], kind, self.text[a:b]])
        identity = digest([fingerprint, start, end])
        return dict(
            id="r-" + identity,
            file_id=item["id"],
            path=item["path"],
            start=start,
            end=end,
            line=bisect.bisect_right(self.lines, a),
            revision=self.revision,
            fingerprint=fingerprint,
            title=title,
            kind=kind,
        )


def outline(ws, main_id, binding):
    catalog = {row["path"]: row for row in ws.files()}
    master = ws.path(main_id).relative_to(ws.root)
    docs, warnings, pieces, positions = {}, [], [], []
    used, bibnames = [], []
    total = 0
    stopped = False

    def load(name):
        if name not in docs:
            row = catalog[name]
            docs[name] = Source(row, ws.bytes(row["id"]))
        return docs[name]

    def locate(raw, parent, suffix):
        p = Path(raw.strip())
        if not p.suffix:
            p = p.with_suffix(suffix)
        if p.is_absolute() or "\\" in str(p):
            return None
        for base in (master.parent, parent):
            # Check catalog membership after normalizing relative paths. Links
            # never appear in the catalog, so they cannot be traversed here.
            name = os.path.normpath(base / p)
            if name in catalog and Path(name).suffix.lower() == suffix:
                return name
        return None

    def add(name, a, b):
        nonlocal total
        if b > a:
            positions.append(total)
            pieces.append((name, a, b))
            total += b - a

    def expand(name, ancestors):
        nonlocal stopped
        if len(pieces) > 20000 or total > 8000000 or len(ancestors) >= 64:
            raise ValueError("主文展开超过上限，请缩小输入或检查重复包含。")
        doc = load(name)
        if name not in used:
            used.append(name)
        start = 0
        for token in re.finditer(INPUT.pattern + r"|\\end\s*\{document\}", doc.mask):
            if token[1] is None:
                add(name, start, token.start())
                stopped = True
                return
            child = locate(token[1], Path(name).parent, ".tex")
            if not child or child in ancestors:
                warnings.append(f"{name} 无法展开 {token[1]}（缺失、越界或循环）")
                continue
            add(name, start, token.start())
            expand(child, ancestors + [child])
            if stopped:
                return
            start = token.end()
        add(name, start, len(doc.text))

    expand(master.as_posix(), [master.as_posix()])
    body = "".join(docs[n].mask[a:b] for n, a, b in pieces)

    def spans(a, b, title, kind):
        ranges = []
        i = max(0, bisect.bisect_right(positions, a) - 1)
        while i < len(pieces) and positions[i] < b:
            n, x, y = pieces[i]
            lo = x + max(0, a - positions[i])
            hi = min(y, x + b - positions[i])
            if lo < hi:
                ranges.append(docs[n].span(lo, hi, title, kind))
            i += 1
        return ranges

    # Resolve only project-local classes/packages. System TeX packages are not
    # part of the manuscript and are never opened through the workspace API.
    styles = []

    def load_style(name):
        if name in styles or name in used:
            return
        if len(styles) >= 256:
            raise ValueError("本地宏包数量超过索引上限。")
        styles.append(name)
        source = load(name)
        scan_packages(source.mask, Path(name).parent)
        for inc in INPUT.finditer(source.mask):
            suffix = Path(inc[1]).suffix or ".tex"
            child = locate(inc[1], Path(name).parent, suffix)
            if child and suffix in {".sty", ".cls", ".tex"}:
                load_style(child)

    def scan_packages(fragment, directory):
        for package in PACKAGE.finditer(fragment):
            suffix = ".cls" if package[1] == "documentclass" or package[1].startswith("LoadClass") else ".sty"
            for raw in package[2].split(","):
                local = locate(raw, directory, suffix)
                if local:
                    load_style(local)

    for name in used:
        scan_packages(docs[name].mask, Path(name).parent)
    local_styles = "\n".join(docs[n].mask for n in styles)
    declarations = local_styles + "\n" + body
    begin_document = re.search(r"\\begin\s*\{document\}", body)
    reading_preamble = local_styles + "\n" + (body[: begin_document.start()] if begin_document else "")
    aliases = dict(KINDS)
    for m in DECL.finditer(declarations):
        label, description = m.groups()
        aliases[label] = KINDS.get(description.lower(), description.lower())
    sections, bibliography, equations = [], [], []
    for m in BIB.finditer(body):
        n = pieces[bisect.bisect_right(positions, m.start()) - 1][0]
        for raw in m[1].split(","):
            name = locate(raw, Path(n).parent, ".bib")
            if name and name not in bibnames:
                bibnames.append(name)
            if not name:
                warnings.append(f"{n} 未找到参考文献库 {raw.strip()}")
    for n in bibnames:
        source = load(n)
        for e in ENTRY.finditer(source.mask):
            bibliography.append(dict(source.span(e.start(1), e.end(1), e[1], "bibliography"), key=e[1]))
    for m in BIBITEM.finditer(body):
        bibliography.extend(dict(r, key=m[1]) for r in spans(m.start(), m.end(), m[1], "bibliography"))

    headings = list(SECTION.finditer(body))
    levels = ["part", "chapter", "section", "subsection", "subsubsection"]
    for i, heading in enumerate(headings):
        end = next((h.start() for h in headings[i + 1 :] if levels.index(h[1]) <= levels.index(heading[1])), len(body))
        section_ranges = spans(heading.start(), end, heading[2], heading[1])
        sections.append(dict(section_ranges[0], ranges=section_ranges, level=levels.index(heading[1])))

    blocks, stack = [], []
    for m in ENV.finditer(body):
        env = m[2]
        if env not in aliases and env != "proof" and env.rstrip("*") not in DISPLAY:
            continue
        if m[1] == "begin":
            stack.append(m)
        elif stack and stack[-1][2] == env:
            start = stack.pop()
            if env.rstrip("*") in DISPLAY:
                for label in keys(LABEL, body[start.end() : m.start()]):
                    equations.extend(dict(r, label=label) for r in spans(start.start(), m.end(), label, "equation"))
            else:
                blocks.append((start, m))
        else:
            warnings.append(f"未配对的环境 {env}")
    warnings.extend(f"未闭合的环境 {m[2]}" for m in stack)
    blocks.sort(key=lambda pair: pair[0].start())
    claims, proofs, names, labels_in, explicit, citation = [], [], defaultdict(list), {}, {}, {}
    prev_claim, prev_end = None, 0
    for begin, close in blocks:
        env = begin[2]
        content = body[begin.end() : close.start()]
        title_match = re.match(r"\s*\[([^\]]*)\]", content)
        name = title_match[1] if title_match else ""
        if env == "proof":
            ranges = spans(begin.start(), close.end(), name or "证明", "proof")
            neighbour = prev_claim if not body[prev_end : begin.start()].strip() else None
            for item in ranges:
                item["proof_id"] = ranges[0]["id"]
            proofs.append((ranges, keys(REF, name) if title_match else None, neighbour, content))
            prev_claim, prev_end = None, close.end()
            continue
        head = re.split(r"\\(?:begin|item)\b", content, maxsplit=1)[0]
        labels = keys(LABEL, head)
        label = labels[0] if len(labels) == 1 else ""
        title = name or label or f"{env}（无标签）"
        ranges = spans(begin.start(), close.end(), title, aliases[env])
        cid = label if label and not names[label] else "claim-" + ranges[0]["id"]
        claim = dict(
            id=cid,
            label=label,
            kind=aliases[env],
            title=title,
            statement=ranges,
            proofs=[],
            refs=[],
            referenced_by=[],
            cites=[],
        )
        part_labels = keys(ITEM_LABEL, content)
        if part_labels:
            claim["part_labels"] = part_labels
        claims.append(claim)
        if label:
            names[label].append(cid)
        if len(labels) > 1:
            warnings.append(f"{title} 含多个标签，请用选区确认")
        labels_in[cid] = keys(LABEL, content)
        explicit[cid] = keys(REF, content)
        citation[cid] = keys(CITE, content)
        prev_claim, prev_end = cid, close.end()
    by_id = {c["id"]: c for c in claims}
    for n, ids in names.items():
        if len(ids) > 1:
            warnings.append(f"标签重复 {n}，请确认归属")
    unassigned = []
    for rr, refs, adjacent, content in proofs:
        cid = adjacent
        if refs is not None:
            unique = names.get(refs[0], []) if refs else []
            cid = unique[0] if len(unique) == 1 else None
            if cid and any(r in names or r not in labels_in[cid] for r in refs[1:]):
                cid = None
        bound = binding.get(rr[0]["id"])
        if bound in by_id:
            cid = bound
        if cid and (bound or len(names.get(by_id[cid]["label"], [])) <= 1):
            by_id[cid]["proofs"].extend(rr)
            explicit[cid] += keys(REF, content)
            citation[cid] += keys(CITE, content)
        else:
            unassigned.extend(rr)
            if claims:
                warnings.append(f"{rr[0]['path']}:{rr[0]['line']} 证明归属待确认")
    for cid, c in by_id.items():
        c["refs"] = list(
            dict.fromkeys(names[r][0] for r in explicit[cid] if len(names.get(r, [])) == 1 and names[r][0] != cid)
        )
        c["cites"] = list(dict.fromkeys(citation[cid]))
        for upstream in c["refs"]:
            by_id[upstream]["referenced_by"].append(cid)
        if not c["proofs"] and c["kind"] in {"theorem", "lemma", "proposition", "corollary"}:
            warnings.append(f"{c['title']} 未匹配独立证明")
    whole = [docs[n].span(0, len(docs[n].text), n, "file") for n in used if docs[n].text]
    # A whole .tex file can be an input inside the preamble or bibliography.
    # Only the expanded document reveals this. Retain byte offsets, not copies
    # of the omitted content, for freezing the user's writing ranges.
    omitted = spans(0, begin_document.end(), "", "excluded") if begin_document else []
    for block in re.finditer(r"\\begin\s*\{thebibliography\}.*?(?:\\end\s*\{thebibliography\}|\Z)", body, re.S):
        omitted.extend(spans(*block.span(), "", "excluded"))
    polish_exclusions = {}
    for span in omitted:
        polish_exclusions.setdefault(span["file_id"], []).append((span["start"], span["end"]))
    for name in styles:
        if name not in used:
            doc = docs[name]
            polish_exclusions[doc.item["id"]] = [(0, doc.byte(len(doc.text)))]
    revisions = {doc.item["id"]: doc.revision for doc in docs.values()}
    revision = digest([main_id, revisions, binding])
    context = context_passages(
        body,
        spans,
        headings,
        sections,
        blocks,
        aliases,
        begin_document.end() if begin_document else 0,
        {e["label"] for e in equations} | set(names),
    )
    # A short manuscript need not contain a label, or even a theorem heading.
    # Count proofs, not files: one proof can cross several input boundaries.
    default_proof = []
    if len(proofs) == 1 and (not claims or (len(claims) == 1 and claims[0]["kind"] != "remark" and not unassigned)):
        default_proof = [r["id"] for r in proofs[0][0]]
    return dict(
        revision=revision,
        revisions=revisions,
        bindings=binding,
        claims=claims,
        sections=sections,
        bibliography=bibliography,
        equations=equations,
        files=list(revisions),
        unassigned_proofs=unassigned,
        default_proof=default_proof,
        whole=whole,
        reading_order=spans(0, len(body), "正文", "fragment"),
        reading_preamble=reading_preamble,
        context_passages=context,
        polish_exclusions=polish_exclusions,
        warnings=warnings,
    )
