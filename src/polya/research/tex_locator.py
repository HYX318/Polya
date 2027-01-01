"""Conservative structural anchors in literal TeX. Never expand or execute TeX."""

import re

from polya.core.errors import must
from polya.manuscript.analysis import ENV, ITEM_LABEL, KINDS, LISTS, MATH_REGION, masked
from polya.manuscript.tex_index import LABEL

KEY = r"[A-Za-z0-9][A-Za-z0-9:._/-]*"
RANGE = re.compile(rf"({KEY})[ \t]*至[ \t]*({KEY})")
ITEMS = re.compile(rf"({KEY})[ \t]*[,，][ \t]*({KEY})(?:[ \t]*(?:与|、|[,，])[ \t]*({KEY}))?")
# Deliberately narrow. Never extract just the familiar words of an arbitrary description.
SIGNED = r"(?:[A-Za-z]|\\[A-Za-z]+)(?:_(?:[A-Za-z0-9]|\\[A-Za-z]+))?\^[+-]"
PROOF = re.compile(rf"({KEY})[ \t]*证明中的[ \t]*({SIGNED})[ \t]*与[ \t]*({SIGNED})")


def _unique(labels, name):
    hits = [m for m in labels if m[1] == name]
    must(hits, f"定位失败，指定页未找到标签定义 {name}。")
    must(len(hits) == 1, f"定位失败，指定页存在重复标签定义 {name}。")
    return hits[0]


def _range(text, labels, start, end, first, last):
    must(first != last, "定位失败，标签范围的首尾必须不同。")
    left, right = _unique(labels, first), _unique(labels, last)
    must(left.start() < right.start(), "定位失败，首尾标签在原文中的顺序相反。")
    adjacent = max(0, start - 3000) <= left.start() and left.end() <= start and not text[left.end() : start].strip()
    must(
        (adjacent or start <= left.start()) and start <= right.start() and right.end() <= end,
        "定位失败，首标签须在引文内或紧邻引文之前，尾标签须在引文内。",
    )
    must(
        not any(start <= m.start() < end and not left.start() <= m.start() <= right.start() for m in labels),
        "定位失败，指定范围未覆盖引文中的首尾标签。",
    )


def _blocks(visible):
    """Yield inner blocks first. A broken nesting cannot bind across a boundary."""
    stack = []
    for token in ENV.finditer(visible):
        if token.start() and visible[token.start() - 1] == "\\":
            continue
        if token[1] == "begin":
            stack.append(token)
        elif stack and stack[-1][2] == token[2]:
            yield stack.pop(), token
        else:
            stack.clear()


def _statement(visible, labels, blocks, parent, start):
    root = _unique(labels, parent)
    must(root.start() >= start - 3000, "定位失败，主标签超出引文的核对范围。")
    owner = next(((a, b) for a, b in blocks if a.end() <= root.start() < b.start()), None)
    must(owner and owner[0][2] in KINDS, "定位失败，主标签不在可识别的定理类环境中。")
    begin, close = owner
    head = re.split(r"\\(?:begin|item)\b", visible[begin.end() : close.start()], maxsplit=1)[0]
    must(
        [m for m in labels if begin.end() <= m.start() < begin.end() + len(head)] == [root],
        "定位失败，无法唯一确定该陈述的主标签。",
    )
    must(
        not any(a[2] in KINDS or a[2] == "proof" for a, b in blocks if begin.end() <= a.start() < close.start()),
        "定位失败，嵌套陈述或证明的归属不明确。",
    )
    return begin, close


def _items(visible, labels, blocks, statement, start, end, names):
    begin, close = statement
    must(begin.end() <= start < end <= close.start(), "定位失败，引文不在主标签所属的陈述内。")
    children = [_unique(labels, name) for name in names]
    # Require the exact list of item labels in the quote, not a nearby ref or label substring.
    item_labels = [
        m[1] for m in ITEM_LABEL.finditer(visible, start, end) if not (m.start() and visible[m.start() - 1] == "\\")
    ]
    must(
        item_labels == names
        and len(set(names)) == len(names)
        and all(start <= m.start() and m.end() <= end for m in children),
        "定位失败，引文中的分项标签与指定标签或顺序不符。",
    )
    # Compare innermost owners. Two nested lists can share an outer list.
    owners = [next((a for a, b in blocks if a.end() <= m.start() and m.end() <= b.start()), None) for m in children]
    must(
        owners[0] and owners[0][2] in LISTS and all(a == owners[0] for a in owners),
        "定位失败，分项标签不属于同一陈述中的同一层列表。",
    )


def _proof(text, visible, blocks, statement, start, end, symbols):
    close = statement[1]
    after = re.compile(r"\s*").match(text, close.end()).end()
    proof = next(((a, b) for a, b in blocks if a[2] == "proof" and a.start() == after), None)
    must(proof and proof[0].end() <= start < end <= proof[1].start(), "定位失败，引文不在该陈述紧接的证明内。")
    begin, finish = proof
    must(
        not visible[begin.end() : finish.start()].lstrip().startswith("[")
        and not any(a[2] in KINDS or a[2] == "proof" for a, b in blocks if begin.end() <= a.start() < finish.start()),
        "定位失败，带标题或嵌套的证明无法仅凭相邻位置确定归属。",
    )
    # Parse the proof, not a clipped excerpt that might start with a closing dollar.
    math = list(MATH_REGION.finditer(visible, begin.end(), finish.start()))
    must(symbols[0] != symbols[1], "定位失败，证明中的两个记号必须不同。")
    for symbol in symbols:
        pattern = re.compile(r"(?<![A-Za-z0-9_\\])" + re.escape(symbol) + r"(?![A-Za-z0-9_^])")
        must(
            any(
                start <= m.start() and m.end() <= end
                for region in math
                for m in pattern.finditer(visible, region.start(), region.end())
            ),
            f"定位失败，证明引文的数学环境中缺少记号 {symbol}。",
        )


def check(text, start, end, locator):
    """Check a recognized structure, returning None for an ordinary literal locator."""
    span, items, proof = (pattern.fullmatch(locator) for pattern in (RANGE, ITEMS, PROOF))
    if not (span or items or proof):
        return None
    # A printed numeric range or comma-separated prose remains a literal anchor.
    if not proof and ":" not in locator and locator in text:
        return None
    visible = masked(text)
    visible = re.sub(r"\\verb\*?([^\w\s])[^\r\n]*?\1", lambda m: " " * len(m[0]), visible)
    labels = [
        m
        for m in LABEL.finditer(visible)
        if not (m.start() and visible[m.start() - 1] == "\\") and m[0] == text[m.start() : m.end()]
    ]
    if span:
        _range(text, labels, start, end, *span.groups())
        return "tex_range"
    match = items or proof
    blocks = list(_blocks(visible))
    statement = _statement(visible, labels, blocks, match[1], start)
    if items:
        _items(visible, labels, blocks, statement, start, end, [k for k in items.groups()[1:] if k])
        return "tex_items"
    _proof(text, visible, blocks, statement, start, end, proof.groups()[1:])
    return "tex_proof"
