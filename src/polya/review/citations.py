"""Citation locators and public bibliographic metadata for permitted lookups."""

import re
import unicodedata

from polya.manuscript.tex_index import CITE

PUBLIC_TERMS = (
    "intermediate value theorem",
    "mean value theorem",
    "local uniform convergence",
    "uniform convergence",
    "compactness",
    "fixed point",
    "monotone semiflows",
    "travelling wave",
    "traveling wave",
    "propagating terrace",
    "monotone systems",
    "Leslie-Gower",
    "integrodifference",
    "reaction-diffusion",
    "Banach space",
    "comparison principle",
    "Arzelà–Ascoli",
    "bistable",
    "counter-propagation",
    "spectral radius",
    "convolution",
    "strong stability",
    "partial order",
    "nonlinear functional analysis",
    "continuous function",
)


def public_terms(files):
    """Never send private paths, author instructions or manuscript sentences to web search."""
    content = "\n".join(files.values())
    terms = [term for term in PUBLIC_TERMS if term.casefold() in content.casefold()]
    dois = {_doi_value(m[1]) for m in _DOI.finditer(content)}
    return (terms + sorted(dois))[:24]


_LOCATOR_KIND = (
    r"\b(?:Theorems?|Thms?|Corollary|Corollaries|Cors?|Lemmas?|Lemmata|Lems?|"
    r"Propositions?|Props?|Definitions?|Defs?|Sections?|Secs?)"
)
_LOCATOR_NUMBER = r"(?:[A-Z]\.\d+(?:\.\d+)*|\d+(?:\.\d+)*[a-z]?)\b"
_LOCATOR_JOIN = r"(?:[\s~]*,[\s~]*(?:(?:and|or)[\s~]+)?|[\s~]+(?:and|or)[\s~]+)"
_LOCATOR_GROUP = (
    rf"({_LOCATOR_KIND})(?:\.(?:[\s~]|\\,)*|(?:[\s~]|\\,)+)"
    rf"({_LOCATOR_NUMBER}(?:{_LOCATOR_JOIN}{_LOCATOR_NUMBER})*)"
)
_LOCATOR = re.compile(_LOCATOR_GROUP, re.I)
_LOCATOR_SET = rf"{_LOCATOR_GROUP}(?:{_LOCATOR_JOIN}{_LOCATOR_GROUP})*"
_BEFORE_CITE = re.compile(_LOCATOR_SET + r"(?:[\s~]+(?:of|in|from))?[\s~]*$", re.I)
_AFTER_CITE = re.compile(r"[\s~]*[,;(][\s~]*" + _LOCATOR_SET, re.I)
_LOCATOR_NAMES = {
    "the": "Theorem",
    "thm": "Theorem",
    "cor": "Corollary",
    "lem": "Lemma",
    "pro": "Proposition",
    "def": "Definition",
    "sec": "Section",
}


def numbered_locators(text):
    """Extract only result types and identifiers, including lists sharing one type."""
    found = []
    for match in _LOCATOR.finditer(text):
        kind = _LOCATOR_NAMES[match[1][:3].lower()]
        found.extend(kind + " " + n for n in re.findall(_LOCATOR_NUMBER, match[2], re.I))
    return list(dict.fromkeys(found))


def cited_locators(text):
    """Only disclose numbered result identifiers associated with an explicit citation."""
    cited = {}
    for match in CITE.finditer(text):
        note = text[match.start() : match.start(1)]
        before = text[max(0, match.start() - 240) : match.start()]
        after = text[match.end() : match.end() + 240]
        prefix = _BEFORE_CITE.search(before)
        suffix = _AFTER_CITE.match(after)
        parts = [prefix[0] if prefix else "", note]
        if suffix:
            # In "\cite{A}, Lemma 2 of \cite{B}", the lemma belongs to B.
            tail = re.sub(r"^[\s~]*(?:(?:of|in|from)[\s~]+)?", "", after[suffix.end() :], flags=re.I)
            if not CITE.match(tail):
                parts.append(suffix[0])
        numbers = numbered_locators(" ; ".join(parts))
        for key in match[1].split(","):
            locators = cited.setdefault(key.strip(), [])
            for locator in numbers:
                if locator not in locators:
                    locators.append(locator)
    return cited


_DOI = re.compile(r"(?<![\w/\\])(?:https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[A-Z0-9._;()/:+-]+)", re.I)
_ARXIV_ID = r"(?:\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(?:v\d+)?"
_ARXIV = re.compile(r"(?:arxiv\s*:\s*|arxiv\.org/(?:abs|pdf)/)(" + _ARXIV_ID + r")\b", re.I)
_NONPUBLIC = re.compile(
    r"\b(?:unpublished|in\s*prep(?:aration)?|submitted|under review|private|draft|"
    r"personal communication|confidential|not for distribution|manuscript in progress|"
    r"internal report|forthcoming|to appear|preprint)\b|"
    r"未发表|未公开|私人通讯|内部稿",
    re.I,
)
_ACCENTS = {
    "'": "\u0301",
    chr(96): "\u0300",
    "^": "\u0302",
    '"': "\u0308",
    "~": "\u0303",
    "=": "\u0304",
    ".": "\u0307",
    "c": "\u0327",
    "v": "\u030c",
    "H": "\u030b",
}


def _doi_value(value):
    value = value.rstrip(".,;")
    while value.endswith(")") and value.count(")") > value.count("("):
        value = value[:-1]
    return value


def _bib_text(value, limit):
    value = re.sub(r"""\\(['\x60^"~=.]|[cvH](?=\s|\{))\s*\{?([A-Za-z])\}?""", lambda m: m[2] + _ACCENTS[m[1]], value)
    value = unicodedata.normalize("NFC", value).replace(r"\&", "&")
    value = " ".join(value.replace("{", "").replace("}", "").replace("~", " ").split()).strip(" ,.")
    if len(value) <= limit and not re.search(r"[\\/@<>]|\.(?:tex|bib|pdf)\b", value, re.I):
        return value
    return ""


def _item_metadata(body):
    # Standard .bbl entries explicitly separate author, title and publication with \newblock.
    blocks = re.split(r"\\newblock\s*", body)
    if len(blocks) >= 3:
        return blocks[0], blocks[1]
    # Ignore line wrapping, but distinguish author initials from sentence boundaries.
    sentence = re.match(r"(.+?[^\W\d_]{2})\.\s+(.+?)\.\s+\S", body)
    plain = re.match(r"(.+?),\s+([^,]+),\s+.+", body)
    formatted = re.match(
        r"(.+?)(?:,\s*|\.\s+)(?:\\(?:emph|textit)\s*\{|\{\\(?:em|it)\s+)"
        r"([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}",
        body,
    )
    if formatted and (not plain or plain.start(2) >= formatted.end(1)):
        return formatted.groups()
    if sentence and (not plain or sentence.end(1) <= plain.end(1)):
        return sentence.groups()
    if plain:
        return plain.groups()
    return "", ""


def _bib_fields(entry, start):
    """Read field boundaries so strings embedded in notes cannot become search metadata."""
    fields = {}
    while m := re.match(r"\s*,?\s*([\w-]+)\s*=\s*", entry[start:]):
        start += m.end()
        if start >= len(entry):
            break
        opening = entry[start]
        a = start + 1 if opening in '{"' else start
        depth = 1 if opening == "{" else 0
        for token in re.finditer(r'\\.|[{}",)]', entry[a:]):
            symbol = token[0]
            if symbol == "{":
                depth += 1
            elif symbol == "}":
                depth -= 1
            if (
                opening == "{"
                and depth == 0
                or opening == '"'
                and symbol == '"'
                and depth == 0
                or opening not in '{"'
                and symbol in ",})"
            ):
                stop = a + token.start()
                fields[m[1].casefold()] = entry[a:stop].strip()
                start = a + token.end() if opening in '{"' else stop
                break
        else:
            break
    return fields


def public_citation(entry, locators):
    """Return identifiers and publication metadata from one matched bibliography entry."""
    bib = re.match(r"\s*@([\w-]+)\s*[({]\s*[^,]+,", entry)
    item = re.match(r"\s*\\bibitem\s*(?:\[[^\]]*\]\s*)?\{[^{}]*\}", entry)
    if not bib and not item:
        return {}
    if bib:
        fields = _bib_fields(entry, bib.end())
        title, authors = fields.get("title", ""), fields.get("author", "")
        year = fields.get("year") or fields.get("date", "")
        ids = " ".join(fields.get(k, "") for k in ("doi", "url", "journal"))
        archive = (fields.get("archiveprefix") or fields.get("eprinttype", "")).lower()
        if archive == "arxiv" or (not archive and re.fullmatch(_ARXIV_ID, fields.get("eprint", ""), re.I)):
            ids += " arXiv:" + fields.get("eprint", "")
        elif not archive:
            ids += " " + fields.get("eprint", "")
        published = bib[1].lower() in (
            "article",
            "book",
            "inbook",
            "incollection",
            "inproceedings",
            "proceedings",
            "conference",
            "phdthesis",
            "mastersthesis",
        )
        private = bib[1].lower() == "unpublished" or _NONPUBLIC.search(
            " ".join(
                fields.get(k, "")
                for k in ("title", "note", "howpublished", "journal", "publisher", "status", "pubstate")
            )
        )
    else:
        body = " ".join(entry[item.end() :].strip().split())
        ids = body
        year_match = re.search(r"\b(?:18|19|20)\d{2}\b", body)
        year = year_match[0] if year_match else ""
        private = _NONPUBLIC.search(body)
        # Common hand-written and BibTeX .bbl styles delimit author, title, then venue.
        authors, title = _item_metadata(body)
        title = re.sub(r"^\\(?:emph|textit)\s*\{(.*)\}\.?$", r"\1", title)
        published = bool(year)
    result = {}
    doi = _DOI.search(ids)
    arxiv = _ARXIV.search(ids)
    if doi:
        result["doi"] = _doi_value(doi[1])
    if arxiv:
        result["arxiv"] = arxiv[1]
    title, authors = _bib_text(title, 280), _bib_text(authors, 320)
    year = re.search(r"\b(?:18|19|20)\d{2}\b", year)
    if not private and (result or published and year) and title and (authors or bib):
        result["title"] = title
        if authors:
            result["authors"] = authors
        if year:
            result["year"] = year[0]
    if result:
        result["locators"] = locators
    return result
