"""Conservative index of literal LaTeX claims and proofs. No TeX execution."""
from bisect import bisect_right
from pathlib import Path
import re

KINDS = {"thm": "theorem", "lem": "lemma", "prop": "proposition", "cor": "corollary"}
KINDS.update({value: value for value in list(KINDS.values())})
ENV = re.compile(r"\\(begin|end)\s*\{(" + "|".join(KINDS) + r"|proof)\}")
INPUT = re.compile(r"\\(?:input|include)\s*\{([^{}\n]+)\}")
LABEL = re.compile(r"\\label\s*\{([^{}]+)\}")
REF = re.compile(r"\\(?:ref|eqref|autoref|[Cc]ref|[Cc]pageref|[Cc]refrange)\*?\s*\{([^{}]+)\}")
CITE = re.compile(r"\\(?:[Cc]ite[tp]?|[Tt]extcite|[Pp]arencite|autocite)\*?\s*"
                  r"(?:\[[^\]]*\]\s*){0,2}\{([^{}]+)\}")


def keys(pattern, text):
    return list(dict.fromkeys(k.strip() for group in pattern.findall(text)
                              for k in group.split(",") if k.strip()))


def index(path: Path) -> dict:
    """Return claims keyed by label, warnings and input files, all JSON-safe."""
    path = Path(path).resolve()
    root = path.parent
    claims, warnings, files = {}, [], []
    fragments, offsets, where = [], [], []
    size = 0

    def add(s, name, number):
        nonlocal size
        if s:
            offsets.append(size)
            where.append((name, number))
            fragments.append(s)
            size += len(s)

    def expand(source, stack):
        name = source.relative_to(root).as_posix()
        if name not in files:
            files.append(name)
        for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(True), 1):
            # Paired backslashes do not escape a following percent.
            line = re.sub(r"(?<!\\)((?:\\\\)*)%.*", r"\1", line)
            start = 0
            for match in INPUT.finditer(line):
                add(line[start:match.start()], name, number)
                target = Path(match[1].strip())
                if not target.suffix:
                    target = target.with_suffix(".tex")
                child = (root / target).resolve()
                if child.is_relative_to(root) and not child.is_file():
                    child = (source.parent / target).resolve()
                if (not child.is_relative_to(root) or not child.is_file()
                        or child in stack or "\\" in match[1]):
                    warnings.append(f"{name}:{number} skipped input {match[1]} (missing, unsafe or cyclic)")
                    add(match[0], name, number)  # Keep a barrier against implicit proof matching.
                else:
                    expand(child, stack + [child])
                start = match.end()
            add(line[start:], name, number)

    expand(path, [path])
    text = "".join(fragments).partition(r"\end{document}")[0]
    pending, proofs, duplicates = [], [], set()
    previous, end = None, 0
    for token in ENV.finditer(text):
        action, env = token.groups()
        file, line = where[bisect_right(offsets, token.start()) - 1]
        loc = f"{file}:{line}"
        if action == "begin":
            if pending:
                warnings.append(f"{loc} nested or unclosed environment, check manually")
            pending.append(token)
            continue
        if not pending or pending[-1][2] != env:
            warnings.append(f"{loc} unmatched {token[0]}")
            previous = None
            continue
        begin = pending.pop()
        if pending:
            continue
        file, line = where[bisect_right(offsets, begin.start()) - 1]
        loc = f"{file}:{line}"
        block = text[begin.start():token.end()]
        body = text[begin.end():token.start()]
        adjacent = previous if not text[end:begin.start()].strip() else None
        previous, end = None, token.end()
        if env == "proof":
            title = re.match(r"\s*\[([^\]]*)\]", body)
            proofs.append((loc, block, title[1] if title else None, adjacent))
            continue
        # Labels inside lists, equations or figures cannot identify the claim.
        head = re.split(r"\\(?:begin|item)\b", body, maxsplit=1)[0]
        labels = keys(LABEL, head)
        if len(labels) != 1:
            warnings.append(f"{loc} {env} has missing or ambiguous label")
            continue
        label = labels[0]
        if label in claims:
            warnings.append(f"{loc} duplicate claim label {label}")
            duplicates.add(label)
            continue
        claims[label] = dict(kind=KINDS[env], file=file, line=line, statement=block,
                             proofs=[], refs=[], cites=[])
        previous = label

    for begin in pending:
        file, line = where[bisect_right(offsets, begin.start()) - 1]
        warnings.append(f"{file}:{line} unclosed {begin[2]}")
    for loc, block, title, adjacent in proofs:
        targets = keys(REF, title) if title is not None else [adjacent]
        target = targets[0] if targets else None
        # A second reference may name a part of the same theorem, not another claim.
        if (target not in claims or target in duplicates
                or any(k in claims or k not in keys(LABEL, claims[target]["statement"])
                       for k in targets[1:])):
            warnings.append(f"{loc} unassigned proof ({title or 'no adjacent claim'})")
            continue
        claims[target]["proofs"].append(block)

    for label, claim in claims.items():
        if not claim["proofs"]:
            warnings.append(f"{claim['file']}:{claim['line']} {label} has no matched proof")
        content = "\n".join([claim["statement"]] + claim["proofs"])
        claim["refs"] = [key for key in keys(REF, content) if key in claims and key != label]
        claim["cites"] = keys(CITE, content)
    return dict(claims=claims, warnings=warnings, files=files)
