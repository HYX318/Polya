"""Build bounded manuscript context and group claims for review."""

import re
from collections import defaultdict

from polya.manuscript.analysis import masked, math_symbols
from polya.manuscript.protection import (
    excluded_ranges,
    prose_text,
)
from polya.manuscript.tex_index import CITE, REF, keys
from polya.review.citations import (
    cited_locators,
    public_citation,
    public_terms,
)


def selected_claims(claims, targets):
    return [
        c
        for c in claims
        if any(
            t["file_id"] == r["file_id"] and t["start"] < r["end"] and r["start"] < t["end"]
            for t in targets
            for r in c["statement"] + c["proofs"]
        )
    ]


def reading_claims(context, targets):
    """Keep the original statement alongside a proof preview, outside the writable targets."""
    by_range = {t["range_id"]: t["id"] for t in targets if t.get("range_id")}
    files = context.get("files", {})
    encoded = {}
    result = []
    for claim in context.get("outline", {}).get("claims", []):
        proofs = [by_range[r["id"]] for r in claim["proofs"] if r["id"] in by_range]
        if not proofs:
            continue
        spans = claim["statement"]
        if any(
            t["file_id"] == r["file_id"] and t["start"] < r["end"] and r["start"] < t["end"]
            for r in spans
            for t in targets
        ):
            continue
        if any(r["path"] not in files for r in spans):
            continue
        parts = []
        for r in spans:
            path = r["path"]
            if path not in encoded:
                encoded[path] = files[path].encode("utf-8")
            parts.append(encoded[path][r["start"] : r["end"]].decode("utf-8"))
        title = claim["title"]
        if claim.get("number"):
            title = f"{claim['kind'].capitalize()} {claim['number']} · {title}"
        result.append(dict(title=title, statement="".join(parts), target_ids=proofs))
    return result


def citation_range(entry, raw):
    """Extend the index's citation key only to the end of this bibliography entry."""
    start, end = entry["start"], entry["end"]
    if entry["path"].lower().endswith(".bib"):
        prefix = re.search(rb"@[\w-]+\s*([({])\s*$", raw[:start])
        if not prefix:
            return start, end
        braces = 1 if prefix[1] == b"{" else 0
        for m in re.finditer(rb"\\[\s\S]|[{}()]|(?m:^[ \t]*@[\w-]+\s*[({])", raw[end:]):
            token = m[0]
            if token.lstrip().startswith(b"@"):
                break
            if token == b"{":
                braces += 1
            elif token == b"}":
                braces -= 1
                if braces == 0 and prefix[1] == b"{":
                    return prefix.start(), end + m.end()
            elif token == b")" and braces == 0 and prefix[1] == b"(":
                return prefix.start(), end + m.end()
    else:
        boundary = re.search(rb"\\bibitem\b|\\end\s*\{thebibliography\}", raw[end:])
        if boundary:
            return start, end + boundary.start()
    return start, end


def preceding_passages(outline, anchors):
    """Find introductions and definitions before each anchor in expanded manuscript order."""
    from bisect import bisect_right

    passages = outline.get("context_passages", [])
    if not passages:
        return []
    offsets = defaultdict(list)
    pos = 0
    for r in outline.get("reading_order", []):
        offsets[r["file_id"]].append((r["start"], r["end"], pos))
        pos += r["end"] - r["start"]

    def position(r, end=False):
        # A flattened environment can extend across several includes.
        point = r["end"] - 1 if end else r["start"]
        for start, stop, base in offsets[r["file_id"]]:
            if start <= point < stop:
                return base + point - start + int(end)
        return -1

    sections = [
        (position(s["ranges"][0]), position(s["ranges"][-1], True), s["id"])
        for s in outline.get("sections", [])
        if s.get("ranges")
    ]
    barriers = sorted(position(r, True) for c in outline.get("claims", []) for r in c["statement"] + c["proofs"])
    prior = [(position(p["ranges"][0]), position(p["ranges"][-1], True), p) for p in passages if p.get("ranges")]
    chosen = {}
    for anchor, text in anchors:
        at = position(anchor)
        if at < 0:
            continue
        ancestors = [s for s in sections if s[0] <= at < s[1]]
        section_id = ancestors[-1][2] if ancestors else ""
        section_start = ancestors[-1][0] if ancestors else 0
        previous_block = bisect_right(barriers, at)
        # Read up to two introductory prose paragraphs since the previous formal block.
        cutoff = max(section_start, at - 6000, barriers[previous_block - 1] if previous_block else 0)
        adjacent = [
            (a, p)
            for a, b, p in prior
            if cutoff <= a < b <= at and p.get("section_id", "") == section_id and p["kind"] == "prose"
        ]
        for a, p in adjacent[-2:]:
            chosen.setdefault(a, (p, "preceding", "相邻上文"))

        # Use the nearest in-scope definition. A name defined differently in
        # several other sections is ambiguous outside those sections.
        used = math_symbols(text)
        candidates = defaultdict(list)
        for a, b, p in prior:
            if 0 <= a < b <= at:
                for symbol in used.intersection(p.get("symbols", [])):
                    candidates[symbol].append((a, p))
        section_rank = {"": 0, **{s[2]: i for i, s in enumerate(ancestors, 1)}}
        for symbol, matches in candidates.items():
            if len(symbol) == 1:
                # Single letters are frequently rebound in successive models.
                matches = [(a, p) for a, p in matches if p.get("section_id", "") == section_id]
            scoped = [
                (section_rank[p.get("section_id", "")], a, p)
                for a, p in matches
                if p.get("section_id", "") in section_rank
            ]
            if scoped:
                _, a, p = max(scoped, key=lambda item: item[:2])
            elif len(matches) == 1:
                a, p = matches[0]
            else:
                continue
            names = sorted(used.intersection(p.get("symbols", [])))
            chosen[a] = (p, "definition", "、".join(names))
    return [chosen[a] for a in sorted(chosen)]


def prose_targets(targets):
    visible = []
    for target in targets:
        if excluded_ranges(target):
            text = prose_text(target)
            if not text.strip():
                continue
            target = dict(target, text=text)
        visible.append(target)
    return visible


def review_context(context, targets, scope, *, prepare_search=False, mode="joint"):
    """Build the model packet from frozen byte ranges before any role or search runs."""
    outline = context.get("outline", {})
    files = context.get("files", {})
    common = {k: context[k] for k in ("preferences", "previous_suggestions", "author_feedback") if k in context}
    language_flow = mode in ("language_flow", "polish")
    if language_flow:
        targets = prose_targets(targets)
    attachments = {} if language_flow else {p: files[p] for p in context.get("reference_paths", []) if p in files}
    prepare_search = prepare_search and not language_flow
    common["reference_paths"] = list(attachments)
    encoded = {}

    def search_metadata(citation_text, keyword_text):
        cited = cited_locators(citation_text)
        citations = []
        focused_sources = []
        focus = context.get("citation_focus", "").casefold()
        for entry in outline.get("bibliography", []):
            path, key = entry["path"], entry["key"]
            if key not in cited or path not in files:
                continue
            if path not in encoded:
                encoded[path] = files[path].encode("utf-8")
            raw = encoded[path]
            start, end = citation_range(entry, raw)
            source = public_citation(masked(raw[start:end].decode("utf-8")), cited[key])
            if not source:
                continue
            if source not in citations:
                citations.append(source)
            if focus:
                identifiers = [key, source.get("doi"), source.get("arxiv"), source.get("title")]
                if (
                    any(
                        re.search(r"(?<!\w)" + re.escape(identifier.casefold()) + r"(?!\w)", focus)
                        for identifier in identifiers
                        if identifier
                    )
                    and source not in focused_sources
                ):
                    focused_sources.append(source)
        if focused_sources:
            citations = focused_sources
            keyword_text = "\n".join(c.get("title", "") for c in citations)
        terms = public_terms({"selection": keyword_text})
        terms.extend(c["doi"] for c in citations if c.get("doi") and c["doi"] not in terms)
        common.update(public_terms=terms, public_citations=citations)

    if scope == "whole":
        if prepare_search:
            # Only citations in the actual manuscript count. Do not search an entire .bib
            # catalogue or author attachments simply because whole-document review was selected.
            body = "\n".join(
                re.split(
                    r"\\(?:begin\s*\{thebibliography\}|bibitem\b|end\s*\{document\})", masked(t["text"]), maxsplit=1
                )[0]
                for t in targets
                if not t["path"].lower().endswith(".bib")
            )
            search_metadata(body, body)
        if mode == "polish":
            # The writing request already contains every selected passage.
            return dict(common, files={}, outline={})
        if language_flow:
            files = {t["path"]: t["text"] for t in targets}
            outline = dict(outline, bibliography=[])
        return dict(
            common,
            files=files,
            outline={
                k: v
                for k, v in outline.items()
                if k not in ("reading_order", "reading_preamble", "context_passages", "polish_exclusions")
            },
        )

    # Files can contain both the selected passage and unrelated results. Slice
    # before serializing, keeping original paths for checking source evidence.
    snippets = defaultdict(dict)
    notes = {}

    def include(span, kind="", title=""):
        path = span["path"]
        start, end = span["start"], span["end"]
        if (
            mode == "polish"
            and kind
            and any(start < b and a < end for a, b in outline.get("polish_exclusions", {}).get(span["file_id"], []))
        ):
            return ""
        if "text" in span:
            text = span["text"]  # authoritative frozen target
        elif path in files:
            if path not in encoded:
                encoded[path] = files[path].encode("utf-8")
            raw = encoded[path]
            if kind == "citation":
                start, end = citation_range(span, raw)
            text = raw[start:end].decode("utf-8")
        else:
            return ""
        covered = any(t["path"] == path and t["start"] <= start and end <= t["end"] for t in targets)
        if mode != "polish" or not covered:
            snippets[path][start, end] = text
        if kind and not covered:
            line = span["line"]
            if start != span["start"]:
                line = encoded[path][:start].count(b"\n") + 1
            notes.setdefault(
                (path, start, end),
                dict(
                    kind=kind,
                    title=title,
                    path=path,
                    line=line,
                    end_line=line + max(0, text.count("\n") - int(text.endswith("\n"))),
                ),
            )
        return text

    def intersects(t, r):
        return t["file_id"] == r["file_id"] and t["start"] < r["end"] and r["start"] < t["end"]

    def metadata(c):
        return {k: c[k] for k in ("id", "kind", "label", "title", "number") if k in c}

    for t in targets:
        include(t)
    selected = selected_claims(outline.get("claims", []), targets)
    local = {}
    basis = [t["text"] for t in targets]
    anchors = [(t, t["text"]) for t in targets]
    proof_basis = []
    for c in selected:
        proofs = [p for p in c["proofs"] if any(intersects(t, p) for t in targets)]
        statements = [s for s in c["statement"] if proofs or any(intersects(t, s) for t in targets)]
        # A selected proof is grounded in its statement; a selected statement
        # can be checked against its own proof when mathematical review is requested.
        texts = [t["text"] for t in targets if any(intersects(t, r) for r in statements + proofs)]
        if proofs:
            original_statement = "".join(include(s, "statement", c["title"]) for s in statements)
            texts.append(original_statement)
            basis.append(original_statement)
            if statements:
                anchors.append((statements[0], original_statement))
            if mode == "polish":
                # A highlighted paragraph often depends on a choice two paragraphs
                # earlier. Follow the proof across inputs, but never import the other
                # proofs of a multipart result or the proofs of cited lemmas.
                ids = {p.get("proof_id", p["id"]) for p in proofs}
                proofs = [p for p in c["proofs"] if p.get("proof_id", p["id"]) in ids]
                proof_text = "".join(include(p, "proof", c["title"]) for p in proofs)
                proof_basis.append(proof_text)
                texts.append(proof_text)
                anchors.append((proofs[0], proof_text))
        elif mode == "polish":
            statements = c["statement"]
            original_statement = "".join(include(s, "statement", c["title"]) for s in statements)
            texts.append(original_statement)
            basis.append(original_statement)
        elif (
            mode not in ("polish", "language_flow")
            and c["kind"] in ("theorem", "lemma", "proposition", "corollary")
            and any(
                t["file_id"] == s["file_id"] and s["start"] <= t["start"] and t["end"] <= s["end"]
                for t in targets
                for s in statements
            )
        ):
            # Only the selected claim's own matched proof, never a cited theorem's proof.
            proofs = c["proofs"]
            proof_text = "\n".join(include(p, "proof", c["title"]) for p in proofs)
            proof_basis.append(proof_text)
            texts.append(proof_text)
        text = masked("\n".join(texts))
        local[c["id"]] = dict(
            metadata(c),
            statement=statements,
            proofs=proofs,
            referenced_by=[],
            refs=keys(REF, text),
            cites=keys(CITE, text),
        )
    if mode == "polish":
        unassigned = outline.get("unassigned_proofs", [])
        ids = {p.get("proof_id", p["id"]) for p in unassigned if any(intersects(t, p) for t in targets)}
        for p in unassigned:
            if p.get("proof_id", p["id"]) in ids:
                proof_basis.append(include(p, "proof", p["title"]))
    selected_text = masked("\n".join(basis))
    selected_refs, selected_cites = set(keys(REF, selected_text)), set(keys(CITE, selected_text))
    proof_text = masked("\n".join(proof_basis))
    refs, cites = selected_refs.union(keys(REF, proof_text)), selected_cites.union(keys(CITE, proof_text))
    search_text = [selected_text]
    by_label = defaultdict(list)
    for c in outline.get("claims", []):
        for label in dict.fromkeys([c["label"], *c.get("part_labels", [])]):
            if label:
                by_label[label].append(c["id"])
    unique = {label: ids[0] for label, ids in by_label.items() if len(ids) == 1}
    referenced = {unique[label] for label in refs if label in unique}
    selected_references = {unique[label] for label in selected_refs if label in unique}
    for c in outline.get("claims", []):
        if c["id"] in referenced and c["id"] not in local:
            for r in c["statement"]:
                excerpt = include(r, "reference", c["title"])
                if prepare_search and c["id"] in selected_references:
                    search_text.append(excerpt)
            local[c["id"]] = dict(metadata(c), statement=c["statement"], proofs=[], refs=[], cites=[], referenced_by=[])
    for c in local.values():
        c["refs"] = list(dict.fromkeys(unique[key] for key in c["refs"] if key in unique and unique[key] != c["id"]))
    equations = [r for r in outline.get("equations", []) if r["label"] in refs]
    bibliography = [] if language_flow else [r for r in outline.get("bibliography", []) if r["key"] in cites]
    for r in equations:
        excerpt = include(r, "equation", r["label"])
        if prepare_search and r["label"] in selected_refs:
            search_text.append(excerpt)
    for r in bibliography:
        include(r, "citation", r["key"])
    # Make citations from the claim's own proof resolvable without forwarding proof prose.
    if prepare_search:
        search_metadata(selected_text + "\n" + proof_text, "\n".join(search_text))

    # Resolve labels on prose, stand-alone assumption lists and notation blocks.
    by_passage_label = defaultdict(list)
    for p in outline.get("context_passages", []):
        for label in refs.intersection(p.get("labels", [])):
            by_passage_label[label].append(p)
    handled = set(unique) | {r["label"] for r in equations}
    for label, passages in by_passage_label.items():
        if label in handled or len(passages) != 1:
            continue
        p = passages[0]
        kind = {"assumption": "assumption", "notation": "definition", "definition": "definition"}.get(
            p["kind"], "reference"
        )
        if p["kind"] == "item" and re.match(
            r"(?:hyp(?:othesis)?|ass(?:um(?:ption)?)?|cond(?:ition)?)[-:.]", label, re.I
        ):
            kind = "assumption"
        for r in p["ranges"]:
            include(r, kind, label)
    for p, kind, title in preceding_passages(outline, anchors):
        for r in p["ranges"]:
            include(r, kind, title)
    for path, text in attachments.items():
        notes[path] = dict(
            kind="attachment", title="追加参考资料", path=path, line=1, end_line=max(1, len(text.splitlines()))
        )
    excerpts = {}
    for path, spans in snippets.items():
        # Drop excerpts already contained in a larger selected interval.
        blocks, end = [], -1
        for (_, b), text in sorted(spans.items(), key=lambda item: (item[0][0], -item[0][1])):
            if b > end:
                blocks.append(text)
                end = b
        excerpts[path] = "\n\n[…]\n\n".join(blocks)
    return dict(
        common,
        files={**excerpts, **attachments},
        context_excerpts=list(notes.values()),
        outline={"claims": list(local.values()), "equations": equations, "bibliography": bibliography},
    )


def review_groups(claims):
    """Connected components among selected claims through a shared lemma or cited work."""
    adjacency = {}
    for c in claims:
        keys = ["claim:" + key for key in [c["id"]] + c["refs"]] + ["cite:" + key for key in c["cites"]]
        for key in keys:
            adjacency.setdefault(key, set()).add(c["id"])
    by_id = {c["id"]: c for c in claims}
    grouped, groups = set(), []
    for c in claims:
        if c["id"] in grouped:
            continue
        pending, members = [c["id"]], []
        while pending:
            cid = pending.pop()
            if cid in grouped:
                continue
            grouped.add(cid)
            members.append(cid)
            current = by_id[cid]
            for key in [cid] + current["refs"]:
                pending.extend(sorted(adjacency["claim:" + key] - grouped))
            for key in current["cites"]:
                pending.extend(sorted(adjacency["cite:" + key] - grouped))
        groups.append(
            dict(
                claims=members,
                referenced_claims=sorted({r for k in members for r in by_id[k]["refs"]}),
                citations=sorted({r for k in members for r in by_id[k]["cites"]}),
            )
        )
    return groups
