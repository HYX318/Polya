"""Select bounded, traceable leads for each proof from the authorised reference corpus.

Terms derived from the unpublished proof never leave this local index as public
queries. Only the author's explicit public searches in literature.public_search are used.
"""

import math
import re
import unicodedata
from collections import Counter

from polya.core.storage import digest
from polya.research import sources

# Search statements and derivations separately so short results aren't swamped by long proofs.
_STOP = set(
    "the for and are any one has let how can may was not but all two per had either both only does more "
    "under what now fix get use its his our these take well new first "
    "denote choose consider hold holds satisfy satisfies gives obtain exists "
    "which that this have with then from proof lemma theorem proposition definition assume such some note "
    "where when hence therefore using there each every real also since above thus given show follows "
    "into corresponding without suppose implies begin end left right mathbb mathcal mathrm "
    "text frac leq geq cdot label eqref ref cite quad qquad mathbf displaystyle "
    "dfrac tfrac operatorname big bigg bigl bigr leftarrow rightarrow infty leqslant geqslant "
    "对于 如果 那么 由此 证明 得到 所以 定理 引理 任意 一个 存在 假设 可以 因此".split()
)
_WORDS = re.compile(r"[\u3400-\u9fff]{2,}|[^\W\d_\u3400-\u9fff]{3,}")
_CJK = re.compile(r"[\u3400-\u9fff]")
_WINDOW = 1400
_PER_AXIS = 4


def _terms(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"\\(?:eqref|ref|cite|label)\s*(?:\[[^\]]*\])?\{[^{}]*\}", " ", text)
    text = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    for token in _WORDS.findall(text):
        if _CJK.match(token):
            for i in range(len(token) - 1):
                pair = token[i : i + 2]
                if pair not in _STOP:
                    yield pair
        elif token not in _STOP and len(token) <= 48:
            yield token


def _segments(pages):
    for page, text in pages.items():
        for start in range(0, len(text), _WINDOW - 240):
            piece = text[start : start + _WINDOW]
            yield page, start, piece, set(_terms(piece))
            if start + _WINDOW >= len(text):
                break


def _rank(documents, index, axes):
    """One best excerpt per source and axis. Do not count a title as an original."""
    ranked = {axis: [] for axis in axes}
    for key, doc in documents.items():
        best = {}
        for page, start, words in index.get(key, ()):
            for axis, weights in axes.items():
                hits = words & weights.keys()
                if not hits:
                    continue
                score = sum(weights[token] for token in sorted(hits))
                if axis not in best or score > best[axis][0]:
                    best[axis] = score, dict(page=page, start=start, matches=sorted(hits))
        for axis, weights in axes.items():
            title = set(_terms(doc["title"])) & weights.keys()
            score, excerpt = best.get(axis, (0, None))
            score += sum(weights[token] for token in sorted(title))
            if score:
                ranked[axis].append((score, key, excerpt))
    return ranked


def _weights(counts, frequency, total):
    scores = {
        word: (1 + math.log1p(count)) * (1 + math.log((total + 1) / (frequency[word] + 1)))
        for word, count in counts.items()
        if frequency[word]
    }
    return {k: scores[k] for k in sorted(scores, key=lambda w: (-scores[w], w))[:36]}


def collect(store, state, claim, evidence_ids):
    """Always include the sources used for mathematical premises and consulted background."""
    documents, index = {}, {}
    queries = {
        "result": Counter(_terms(claim["statement"])),
        "method": Counter(_terms(claim["candidate"]["derivation"])),
    }
    wanted = set(queries["result"]) | set(queries["method"])
    frequency = Counter()
    segments = 0
    for key, doc in sorted(state["sources"].items()):
        if not doc["allow_api"] or sources.purpose(doc, state["brief"]) != "reference":
            continue
        documents[key] = doc
        segments += 1
        frequency.update(wanted.intersection(_terms(doc["title"])))
        if not sources.readable(doc):
            continue
        # Keep only matching offsets, never the entire corpus in memory.
        for page, start, _, words in _segments(sources.pages_for(store, doc)):
            segments += 1
            hits = wanted & words
            if hits:
                index.setdefault(key, []).append((page, start, hits))
                frequency.update(hits)
    axes = {axis: _weights(terms, frequency, segments) for axis, terms in queries.items()}
    required = {state["evidence"][k]["source"] for k in evidence_ids}
    required.update(k for k in state.get("prior_supplied", []) if k in documents)
    required.update(
        r["source"]
        for r in state.get("inquiries", [])
        if r["source"] in documents and r["status"] == "found" and r.get("purpose") == "reference"
    )
    required.update(k for k, doc in documents.items() if doc["required"])
    selected = {k: {} for k in sorted(required)}
    for axis, ranked in _rank(documents, index, axes).items():
        for i, (_, key, excerpt) in enumerate(sorted(ranked, key=lambda x: (-x[0], x[1]))):
            if i < _PER_AXIS or key in required:
                row = selected.setdefault(key, {})
                if excerpt and excerpt not in row.values():
                    row[axis] = excerpt
    # Small catalogues may use completely different terminology from the candidate.
    # Give the reviewer their titles as well, even if a literal match was impossible.
    if len(documents) <= _PER_AXIS:
        for key in documents:
            selected.setdefault(key, {})
    leads, entries = [], []
    for key, excerpts in selected.items():
        doc = documents[key]
        header = {}
        if excerpts or (not doc["title"] and sources.readable(doc)):
            pages = sources.pages_for(store, doc)
            if not doc["title"] and pages:
                page = next(iter(pages))
                header[page] = pages[page][:600]
            for excerpt in excerpts.values():
                start = excerpt["start"]
                excerpt["text"] = pages[excerpt["page"]][start : start + _WINDOW]
        leads.append(
            dict(source=sources.metadata(doc), available=sources.readable(doc), excerpts=excerpts, header=header)
        )
        entries.append(
            dict(
                id=key,
                available=sources.readable(doc),
                header=list(header),
                matches=[
                    dict(axis=k, page=v["page"], start=v["start"], length=len(v["text"]), digest=digest(v["text"]))
                    for k, v in excerpts.items()
                ],
            )
        )
    scope = dict(
        references=len(documents),
        originals=sum(sources.readable(doc) for doc in documents.values()),
        terms={k: list(v) for k, v in axes.items()},
        entries=entries,
        public=[
            dict(provider=r["provider"], query=r["query"], count=len(r["ids"]))
            for r in state.get("searches", [])
            if r.get("scope") == state.get("scope") and "error" not in r
        ],
    )
    return scope, leads
