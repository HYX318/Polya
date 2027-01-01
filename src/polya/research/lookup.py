"""Bounded, local hints from authorised page text. A search hit is never evidence."""

import re

from polya.core.errors import must
from polya.core.storage import digest
from polya.manuscript.analysis import masked
from polya.manuscript.tex_index import LABEL

MAX_CHARS = 3200
MAX_QUERY = 160
_BREAK_CHARS = 1200
_NUMBER = r"[1-9][0-9]{0,3}(?:\.[1-9][0-9]{0,3}){0,2}"
_SECTION = re.compile(
    rf"(?:(?<![a-z])(?:section|sec\.?|§)\s*({_NUMBER})(?![a-z0-9]|\.\d|\s*[-–—,]\s*\d)"
    rf"|第\s*({_NUMBER})\s*节)",
    re.I,
)
_PAGE = re.compile(r"(?:pdf\s*:\s*|page\s+|p\.\s*)([1-9]\d{0,5})|第\s*([1-9]\d{0,5})\s*页", re.I)
_HAN_ITEM = r"(?:定义|定理|引理|命题|推论|假设|注记|例|方程)"
_ITEM = re.compile(
    rf"(?:(?:definition|lemma|theorem|corollary|proposition|remark|example|equation)\s+|{_HAN_ITEM}\s*)"
    r"(?:\d+(?:\.\d+)*|[a-z])",
    re.I,
)
_PRINTED_ITEM = re.compile(
    r"^[ \t]*(?:(?:(?P<definition>definition|deﬁnition|定义)|lemma|theorem|proposition|corollary|"
    r"assumption|hypothesis|remark|example|定理|引理|命题|推论|假设|注记|例)[ \t]*\d+(?:\.\d+)*|proof\b|证明[.．：:])",
    re.I | re.M,
)
# Match typeset Latin ligatures in place. Normalising the original would shift
# excerpt boundaries and invalidate the verbatim evidence offsets.
_LIGATURES = {"ffi": "ﬃ|ﬀi|fﬁ", "ffl": "ﬄ|ﬀl|fﬂ", "ff": "ﬀ", "fi": "ﬁ", "fl": "ﬂ", "st": "ﬅ|ﬆ"}
_LATIN = re.compile("|".join(_LIGATURES), re.I | re.ASCII)
_SEPARATE = str.maketrans({c: c.casefold() for c in "ﬀﬁﬂﬃﬄﬅﬆ"})
_HEADING = re.compile(
    r"(?<!\\)\\(?:(section|subsection|subsubsection)\b\s*(?:(\*)\s*)?(?=[{\[])"
    r"|(?:appendix|chapter|input|include|endinput|bibliography)\b|end\s*\{document\}"
    r"|(?:setcounter|addtocounter)\s*\{(?:secnumdepth|(?:sub){0,2}section)\})"
)
_TITLE = re.compile(r"(?:\[[^\]\r\n]*\]\s*)?\{((?:[^{}]|\{[^{}]*\})+)\}")
_NEXT_LABEL = re.compile(r"\s*\\label\s*\{([\w:./-]{1,80})\}")
_COMMON = set(
    "a an the and or of with from this that for are how all text document full page "
    "section chapter model theorem lemma proof equation definition reference example "
    "全文 完整 原文 文献 全部 章节 模型 定理 证明 引理 方程 定义".split()
)


def _visible(text):
    # Search without interpreting TeX. Masked spans preserve offsets into the original.
    return re.sub(r"\\verb\*?([^\w\s])[^\r\n]*?\1", lambda m: " " * len(m[0]), masked(text))


def _titles(pages):
    """Literal, short section headings only. Do not infer numbers or expand macros."""
    for key, text in pages.items():
        if not key.startswith("text:"):
            continue
        visible = _visible(text)
        for heading in _HEADING.finditer(visible):
            if not heading[1] and re.match(r"\\(?:end|bibliography|appendix)", heading[0]):
                return
            if heading[1] not in ("section", "subsection"):
                continue
            match = _TITLE.match(visible, heading.end(), heading.end() + 256)
            if not match or re.search(r"\n\s*\n|\\(?:par|section|subsection)\b", match[1]):
                continue
            title = " ".join(match[1].split())
            if title and title.isprintable() and len(title) <= MAX_QUERY:
                label = _NEXT_LABEL.match(visible, match.end(), match.end() + 128)
                yield key, heading.start(), title, label[1] if label else ""


def heading_hints(pages: dict[str, str]) -> list[str]:
    """Bounded navigation hints for a missing section, with no surrounding prose."""
    hints, remaining = [], 1000
    for _, _, title, label in _titles(pages):
        item = title + (r" \label{" + label + "}" if label else "")
        if len(item) > remaining:
            break
        hints.append(item)
        remaining -= len(item)
        if len(hints) == 20:
            break
    return hints


def _section(pages, budget, *, number="", anchor=None):
    """Start at an explicit title anchor or article number. Stop at a structural boundary."""
    target = [int(v) for v in number.split(".")] if number else []
    scope = len(target)
    counters = [0, 0, 0]
    result = {}
    for key, text in pages.items():
        if not key.startswith("text:"):
            continue
        start = 0 if result else None
        for heading in _HEADING.finditer(_visible(text)):
            depth = {"section": 1, "subsection": 2, "subsubsection": 3}.get(heading[1], 0)
            if start is not None and depth <= scope:
                part = text[start : heading.start()][:budget]
                if part.strip():
                    result[key] = part
                return result
            if anchor:
                if (key, heading.start()) == anchor:
                    start, scope = heading.start(), depth
                continue
            if not depth:
                return {}
            if heading[2]:
                continue
            counters[depth - 1] += 1
            counters[depth:] = [0] * (3 - depth)
            if counters[:depth] == target:
                start = heading.start()
        if start is not None:
            result[key] = text[start : start + budget]
            budget -= len(result[key])
            if not budget or len(result) == 2:
                return result
    return result


def _windows(pages, hits, budget):
    output = {}
    for n, (key, left, right) in enumerate(hits):
        if left >= right or right - left > budget:
            continue
        text = pages[key]
        size = max(right - left, budget // (len(hits) - n))
        start = max(0, min(left - (size - (right - left)) // 3, len(text) - size))
        output[key] = text[start : start + size]
        budget -= len(output[key])
    return output


def item_query(query):
    """Drop one printed delimiter only after a complete numbered reference."""
    if query.endswith((".", "．", "。", ":", "：")):
        candidate = query[:-1].rstrip()
        if _ITEM.fullmatch(candidate.casefold()):
            return candidate
    return query


def phrase_pattern(query):
    """Allow typographic variants only for finding hints, never for verifying a quote."""
    query = item_query(query)
    chinese = re.fullmatch(rf"({_HAN_ITEM})\s*(\d+(?:\.\d+)*)", query)
    parts = chinese.groups() if chinese else query.translate(_SEPARATE).split()
    literal = (r"\s*" if chinese else r"\s+").join(map(re.escape, parts))
    phrase = _LATIN.sub(lambda m: "(?:" + m[0] + "|" + _LIGATURES[m[0].lower()] + ")", literal)
    end = r"(?![a-z0-9]|\.\d)" if query[-1].isdigit() else r"(?![a-z0-9])"
    return re.compile(r"(?<![a-z0-9])" + phrase + end, re.I)


def _keywords(pages, query, budget):
    words = {
        w.casefold()
        for w in re.findall(r"[^\W\d_]+", query)
        if len(w) >= (3 if w.isascii() else 2) and w.casefold() not in _COMMON
    }
    # Prefer a named heading over mentions of its title in the introduction.
    wanted = " ".join(query.split()).casefold()
    anchor = None
    for key, offset, title, _ in _titles(pages):
        if title.casefold() == wanted:
            if anchor:
                return {}
            anchor = key, offset
    if anchor:
        return _section(pages, budget, anchor=anchor)
    numbered = _ITEM.fullmatch(item_query(wanted))
    if not words and not numbered:
        return {}
    # Literal phrase first. Only accept reordered keywords if *all* are close together.
    phrase = phrase_pattern(query)
    heading = re.compile(r"^[ \t]*(" + phrase.pattern + ")", re.I | re.M) if numbered else None
    headings, exact, nearby = [], [], []
    for key, text in pages.items():
        visible = _visible(text) if key.startswith("text:") and "\\" in text else text
        if heading and (match := heading.search(visible)):
            headings.append((key, match.start(1), match.end(1)))
            if len(headings) == 2:
                break
            continue
        match = phrase.search(visible)
        if match and len(exact) < 2:
            exact.append((key, match.start(), match.end()))
            if not numbered and len(exact) == 2:
                break
        elif not exact and len(nearby) < 2 and 2 <= len(words) <= 8 and not re.search(r"\d", query):
            latest = {}
            for term in re.finditer(r"[^\W\d_]+", visible):
                word = term[0].casefold()
                if word in words:
                    latest[word] = term.start()
                    if len(latest) == len(words) and term.end() - min(latest.values()) <= min(480, budget):
                        nearby.append((key, min(latest.values()), term.end()))
                        break
    return _windows(pages, headings or exact or nearby, budget)


def page_key(query):
    page = _PAGE.fullmatch(query.strip())
    return "pdf:" + (page[1] or page[2]) if page else None


def find(pages: dict[str, str], query: str, *, limit=MAX_CHARS) -> dict[str, str]:
    """Return at most two contiguous, verbatim page slices. No broad fallback on a miss."""
    if not isinstance(query, str) or len(query) > MAX_QUERY or type(limit) is not int or limit <= 0:
        return {}
    query = query.strip()
    budget = min(limit, MAX_CHARS)
    if not query or not query.isprintable():
        return {}
    key = page_key(query)
    if key:
        return {key: pages[key][:budget]} if pages.get(key) else {}
    label = LABEL.fullmatch(query)
    if label or re.fullmatch(r"[a-zA-Z][\w./-]*:[\w:./-]+", query):
        name = label[1] if label else query
        hits = []
        for key, text in pages.items():
            if not key.startswith("text:"):
                continue
            for match in LABEL.finditer(_visible(text)):
                if (
                    match[1] == name
                    and match[0] == text[match.start() : match.end()]
                    and not (match.start() and text[match.start() - 1] == "\\")
                ):
                    if hits:
                        return {}
                    hits.append((key, match.start(), match.end()))
        if hits:
            for key, offset, _, title_label in _titles(pages):
                if key == hits[0][0] and title_label == name:
                    return _section(pages, budget, anchor=(key, offset))
        return _windows(pages, hits, budget)
    sections = list(_SECTION.finditer(query))
    if sections:
        if len(sections) > 1:
            return {}
        return _section(pages, budget, number=sections[0][1] or sections[0][2])
    return _keywords(pages, query, budget)


def trailing_item(text):
    """Identify the last numbered item at the page break in the original typography."""
    headings = list(_PRINTED_ITEM.finditer(text, max(0, len(text) - _BREAK_CHARS)))
    if headings and not re.match(r"\s*(?:proof|证明|remark|注记)", headings[-1][0], re.I):
        return headings[-1]


def comparison(pages, query):
    """Keep an item near a PDF page break together, within the original lookup budget.

    This is only for comparing authorised originals. An explicit page lookup
    elsewhere still returns exactly that page. Never join quotes across pages.
    """
    block = find(pages, query)
    if len(block) != 1:
        return block
    key = next(iter(block))
    if not re.fullmatch(r"pdf:[1-9]\d{0,5}", key):
        return block
    number = int(key[4:])
    physical = page_key(query)
    for first in (number, number - 1):
        left, right = f"pdf:{first}", f"pdf:{first + 1}"
        before, after = pages.get(left, ""), pages.get(right, "")
        if not before or not after:
            continue
        heading = trailing_item(before)
        if not heading:
            continue
        boundary = _PRINTED_ITEM.search(after)
        head = after[: boundary.start() if boundary else None]
        if len(head.strip()) < 16:
            continue
        # Locate the break in the full page, even on a page longer than the
        # normal reading budget. A named phrase must remain in the chosen item.
        tail = before[-(MAX_CHARS - min(_BREAK_CHARS, len(head))) :]
        pair = {left: tail, right: head[: MAX_CHARS - len(tail)]}
        if not physical:
            anchor = before[heading.start() :] if key == left else pair[right]
            if not phrase_pattern(query).search(anchor):
                continue
        return pair
    return block


def adjacent(pages, block):
    """Two verbatim pieces on opposite sides of the same physical PDF break."""
    if len(block) != 2 or not all(k in pages and block[k] and re.fullmatch(r"pdf:[1-9]\d{0,5}", k) for k in block):
        return False
    a, b = sorted(block, key=lambda k: int(k[4:]))
    return int(b[4:]) == int(a[4:]) + 1 and pages[a].endswith(block[a]) and pages[b].startswith(block[b])


def slices(pages, windows):
    """Rebuild exact slices from the checksum-protected original, never from model text."""
    must(isinstance(windows, dict), "缺少局部阅读范围。", 409)
    result = {}
    for key, region in windows.items():
        must(isinstance(region, dict), "局部阅读记录无效。", 409)
        start, end = region.get("start"), region.get("end")
        must(
            key in pages and type(start) is int and type(end) is int and 0 <= start < end <= len(pages[key]),
            "局部阅读范围无效。",
            409,
        )
        text = pages[key][start:end]
        must(digest(text) == region.get("digest"), "局部阅读片段已改变。", 409)
        result[key] = text
    must(sum(map(len, result.values())) <= MAX_CHARS, "局部阅读范围过大。", 409)
    return result
