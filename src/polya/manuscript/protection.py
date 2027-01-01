"""Protected TeX ranges and validation of proposed prose edits."""

import re

from polya.core.errors import must
from polya.manuscript import analysis as manuscript


def protected_ranges(source):
    """Character boundaries of verbatim math, commands, arguments and comments."""
    # Consume balanced arguments of unknown macros: a macro can change its
    # meaning based on any of its arguments. Prose outside macros stays editable.
    token = re.compile(
        r"\\begin\s*\{(equation\*?|align\*?|alignat\*?|multline\*?|gather\*?|flalign\*?|eqnarray\*?|math|displaymath|tikzpicture|verbatim\*?|lstlisting|minted|comment)\}|"
        r"\\\[|\\\(|\$\$?|%|\\[A-Za-z@]+\*?|\\.|[{}&#_^~]"
    )
    linebreak = re.compile(r"[\r\n]")
    argument = re.compile(r"[ \t]*([\[{])")
    i = 0
    while True:
        m = token.search(source, i)
        if not m:
            return
        s, start, i = m[0], m.start(), m.end()
        closing = None
        if m[1]:
            closing = r"\end{" + m[1] + "}"
        elif s in {r"\[", r"\(", "$", "$$"}:
            closing = {r"\[": r"\]", r"\(": r"\)"}.get(s, s)
        if closing:
            pattern = re.compile(r"(?<!\\)(?:\\\\)*" + re.escape(closing))
            finish = pattern.search(source, i)
            i = finish.end() if finish else len(source)
        elif s == "%":
            finish = linebreak.search(source, i)
            i = finish.start() if finish else len(source)
        elif s in (r"\verb", r"\verb*") and i < len(source):
            end = source.find(source[i], i + 1)
            i = end + 1 if end >= 0 else len(source)
        elif s.startswith("\\") and len(s) > 1 and s[1].isalpha():
            while True:
                arg = argument.match(source, i)
                if not arg:
                    break
                opening = arg[1]
                delim = "}" if opening == "{" else "]"
                depth, j = 1, arg.end()
                while depth and j < len(source):
                    ch = source[j]
                    if ch == "\\":
                        j += 2
                        continue
                    depth += (ch == opening) - (ch == delim)
                    j += 1
                i = min(len(source), j)
        yield start, i


def protected(source):
    return [source[a:b] for a, b in protected_ranges(source)]


def check_polish(before, after):
    must(protected(before) == protected(after), "文字修改须保留公式、标签、引文和结构命令。", 422)
    # Catch common prose-only changes of mathematical strength even without TeX.
    strength = re.compile(
        r"\b(?:unique(?:ness|ly)?|at most|at least|strict(?:ly)?|non-?strict(?:ly)?|"
        r"uniform(?:ly)?|all|every|each|some|not|never|cannot|no)\b|"
        r"不成立|不收敛|不连续|不唯一|至多|至少|唯一|一致收敛|逐点收敛",
        re.I,
    )

    def signature(text, include_each=False):
        # An introductory 'first of all' is not a universal quantifier.
        text = re.sub(r"\b(?:first of all|after all|it is not (?:hard|difficult) to see that)\b", "", text, flags=re.I)
        text = re.sub(r"\s+", " ", text)
        signals = []
        for m in strength.finditer(text):
            term = m[0].lower()
            if term != "each" or include_each:
                signals.append("all" if term in ("every", "each") else term)
        for m in re.finditer(r"\b(?:unique(?:ness|ly)?|uniqueness of)\b", text, re.I):
            nearby = text[max(0, m.start() - 40) : m.end() + 55].split(".")
            phrase = next((x for x in nearby if re.search("uniqu", x, re.I)), "")
            signals.append(tuple(re.findall(r"\b(?:speeds?|waves?|profiles?|solutions?)\b", phrase.lower())))
        return signals

    must(
        signature(before) == signature(after) or signature(before, True) == signature(after, True),
        "请保留原有量词、否定、唯一性和严格性。",
        422,
    )


def prose_text(target):
    """Text visible to the language editor, with disjoint prose kept apart."""
    text = target["text"]
    ranges = excluded_ranges(target)
    if not ranges:
        return text
    starts = [0] + [b for a, b in ranges]
    ends = [a for a, b in ranges] + [len(text)]
    return "\n\n[…]\n\n".join(text[a:b] for a, b in zip(starts, ends) if text[a:b].strip())


def excluded_ranges(target):
    return target.get("nonprose_ranges", target.get("bibliography_ranges", []))


def check_prose_range(target, before):
    a = target["text"].index(before)
    b = a + len(before)
    must(
        not any(a < end and start < b for start, end in excluded_ranges(target)),
        "这项建议触及参考文献表或其他受保护内容，请只修改正文。",
        422,
    )


def nonprose_ranges(source, path, bibliography):
    """Exclude material outside the body, even for a whole-file selection."""
    if not path.lower().endswith(".tex"):
        return [(0, len(source))]
    visible = manuscript.masked(source)
    begin = re.search(r"\\begin\s*\{document\}", visible)
    end = re.search(r"\\end\s*\{document\}", visible)
    spans = list(bibliography)
    if begin:
        spans.append((0, begin.end()))
    if end:
        spans.append((end.start(), len(source)))
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged
