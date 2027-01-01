"""Rehydrate bounded, verbatim reference context from local lookup records."""

import re

from polya.core.errors import must
from polya.research import demand, lookup, sources


def _page(key):
    must(isinstance(key, str) and re.fullmatch(r"(pdf|text):[1-9][0-9]{0,5}", key), "资料页号无效。", 409)
    kind, number = key.split(":")
    return kind, int(number)


def _regions(store, state, row, originals):
    key = row["source"]
    windows = row.get("windows")
    must(
        isinstance(windows, dict)
        and 1 <= len(windows) <= 2
        and all(
            isinstance(w, dict)
            and type(w.get("start")) is int
            and type(w.get("end")) is int
            and isinstance(w.get("digest"), str)
            for w in windows.values()
        ),
        "缺少有效的查找片段。",
        409,
    )
    doc = state["sources"].get(key)
    must(
        doc and doc.get("id") == key and sources.purpose(doc, state["brief"]) == "reference",
        "资料来源或用途已改变，请重新核对。",
        409,
    )
    if key not in originals:
        originals[key] = sources.pages_for(store, doc)
    demand.slices(originals[key], windows)  # checks bounds, digest and per-lookup size
    return [(_page(page), window["start"], window["end"]) for page, window in windows.items()]


def _blocks(source, pages, regions):
    """Coalesce overlap, preserving gaps and physical page boundaries."""
    merged = []
    for page, start, end in sorted(regions):
        if merged and merged[-1][0] == page and start <= merged[-1][2]:
            merged[-1][2] = max(merged[-1][2], end)
        else:
            merged.append([page, start, end])
    block = {}
    previous = None
    for (kind, number), start, end in merged:
        key = f"{kind}:{number}"
        # The transport sorts object keys. Split at 9 → 10 etc. to keep reading order.
        if block and (start != 0 or previous != (kind, number - 1) or key < next(reversed(block))):
            yield dict(source=source, pages=block)
            block = {}
        block[key] = pages[key][start:end]
        previous = (kind, number) if end == len(pages[key]) else None
    if block:
        yield dict(source=source, pages=block)


def collect(store, state):
    """Latest successful reference lookup plus one complementary lookup, adjacent pages first."""
    rows = [
        row
        for row in reversed(state.get("inquiries", []))
        if row.get("purpose") == "reference" and row.get("intent") == "context" and row.get("status") == "found"
    ]
    if not rows:
        return []
    recalls = state.get("context_recalls", [])
    if recalls and recalls[-1]["at_count"] == len(state["inquiries"]):
        index = recalls[-1]["index"]
        must(type(index) is int and 0 <= index < len(state["inquiries"]), "查找记录编号无效。", 409)
        chosen = state["inquiries"][index]
        must(chosen in rows, "调取的记录不是已定位的参考背景。", 409)
        rows.remove(chosen)
        rows.insert(0, chosen)
    originals = {}
    latest = rows[0]["source"]
    current = _regions(store, state, rows[0], originals)
    selected = {latest: current}
    adjacent = {f"{kind}:{number + delta}" for (kind, number), _, _ in current for delta in (-1, 1)}

    def neighbor(row):
        return (
            row["source"] == latest and isinstance(row.get("windows"), dict) and not adjacent.isdisjoint(row["windows"])
        )

    # Stable sorting keeps the newest first among equally relevant lookups.
    for row in sorted(rows[1:], key=neighbor, reverse=True):
        key = row["source"]
        regions = _regions(store, state, row, originals)
        if key == latest and all(
            any(page == p and a <= start and end <= b for p, a, b in current) for page, start, end in regions
        ):
            continue
        selected.setdefault(key, []).extend(regions)
        break
    blocks = [block for key, regions in selected.items() for block in _blocks(key, originals[key], regions)]
    must(
        sum(len(text) for block in blocks for text in block["pages"].values()) <= 2 * lookup.MAX_CHARS,
        "背景片段超过查找范围。",
        409,
    )
    return blocks
