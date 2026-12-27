"""Bounded, local hints from authorised page text. A search hit is never evidence."""
import re

from manuscript import masked
from tex_index import LABEL


MAX_CHARS = 3200
MAX_QUERY = 160
_NUMBER = r"[1-9][0-9]{0,3}(?:\.[1-9][0-9]{0,3}){0,2}"
_SECTION = re.compile(rf"(?:(?<![a-z])(?:section|sec\.?|§)\s*({_NUMBER})(?![a-z0-9]|\.\d|\s*[-–—,]\s*\d)"
                      rf"|第\s*({_NUMBER})\s*节)", re.I)
_PAGE = re.compile(r"(?:pdf\s*:\s*|page\s+|p\.\s*)([1-9]\d{0,5})|第\s*([1-9]\d{0,5})\s*页", re.I)
_HEADING = re.compile(
    r"(?<!\\)\\(?:(section|subsection|subsubsection)\b\s*(?:(\*)\s*)?(?=[{\[])"
    r"|(?:appendix|chapter|input|include|endinput|bibliography)\b|end\s*\{document\}"
    r"|(?:setcounter|addtocounter)\s*\{(?:secnumdepth|(?:sub){0,2}section)\})")
_TITLE = re.compile(r"(?:\[[^\]\r\n]*\]\s*)?\{((?:[^{}]|\{[^{}]*\})+)\}")
_NEXT_LABEL = re.compile(r"\s*\\label\s*\{([\w:./-]{1,80})\}")
_COMMON = set("a an the and or of with from this that for are how all text document full page "
              "section chapter model theorem lemma proof equation definition reference example "
              "全文 完整 原文 文献 全部 章节 模型 定理 证明 引理 方程 定义".split())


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
                part = text[start:heading.start()][:budget]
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
            result[key] = text[start:start + budget]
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
        output[key] = text[start:start + size]
        budget -= len(output[key])
    return output


def _keywords(pages, query, budget):
    words = {w.casefold() for w in re.findall(r"[^\W\d_]+", query)
             if len(w) >= (3 if w.isascii() else 2) and w.casefold() not in _COMMON}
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
    if not words and not re.fullmatch(r"(?:lemma|theorem|proposition|equation)\s+(?:\d+(?:\.\d+)*|[a-z])", query, re.I):
        return {}
    # Literal phrase first. Only accept reordered keywords if *all* are close together.
    end = r"(?![a-z0-9]|\.\d)" if query[-1].isdigit() else r"(?![a-z0-9])"
    phrase = re.compile(r"(?<![a-z0-9])" + r"\s+".join(map(re.escape, query.split())) + end, re.I)
    exact, nearby = [], []
    for key, text in pages.items():
        visible = _visible(text) if key.startswith("text:") and "\\" in text else text
        match = phrase.search(visible)
        if match:
            exact.append((key, match.start(), match.end()))
            if len(exact) == 2:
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
    return _windows(pages, exact or nearby, budget)


def find(pages: dict[str, str], query: str, *, limit=MAX_CHARS) -> dict[str, str]:
    """Return at most two contiguous, verbatim page slices. No broad fallback on a miss."""
    if not isinstance(query, str) or len(query) > MAX_QUERY or type(limit) is not int or limit <= 0:
        return {}
    query = query.strip()
    budget = min(limit, MAX_CHARS)
    if not query or not query.isprintable():
        return {}
    page = _PAGE.fullmatch(query)
    if page:
        key = "pdf:" + (page[1] or page[2])
        return {key: pages[key][:budget]} if pages.get(key) else {}
    label = LABEL.fullmatch(query)
    if label or re.fullmatch(r"[a-zA-Z][\w./-]*:[\w:./-]+", query):
        name = label[1] if label else query
        hits = []
        for key, text in pages.items():
            if not key.startswith("text:"):
                continue
            for match in LABEL.finditer(_visible(text)):
                if (match[1] == name and match[0] == text[match.start():match.end()]
                        and not (match.start() and text[match.start()-1] == "\\")):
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
