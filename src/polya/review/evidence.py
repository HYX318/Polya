"""Sanitize citation evidence and detect unverified references."""

import re

from polya.core.source_urls import document_url
from polya.core.storage import now
from polya.review.citations import (
    numbered_locators,
)


def _result_numbers(locator):
    numbers = set(numbered_locators(locator))
    return {item for item in numbers if not item.startswith("Section ")} or numbers


def clean_sources(result, *, files=None, reference_paths=(), public=None, queries=(), from_search=False):
    sources = []
    for raw in result.get("sources", []):
        source = dict(raw, date=now()[:10])
        if source["relation"] in ("direct", "adapt"):
            unknown = source["locator"].strip().lower() in ("", "unknown", "none", "unavailable", "未知")
            if from_search or source["access"] != "full_text" or unknown:
                source["relation"] = "unverified"
        if source["relation"] == "no_match" and not queries and source["url"] not in (files or {}):
            source.update(relation="unverified", access="unavailable")
        if source["url"].startswith(("javascript:", "file:", "data:")):
            source["url"] = ""
            source["relation"] = "unverified"
        if source["relation"] in ("direct", "adapt"):
            quote = " ".join(source.get("excerpt", "").split())
            path = source["url"]
            local = (files or {}).get(path, "")
            local_text = local and (
                path.lower().endswith(".tex") or (path.lower().endswith(".pdf") and path in reference_paths)
            )
            local_match = local_text and len(quote) >= 12 and quote in " ".join(local.split())
            url = document_url(path) if path.startswith(("http://", "https://")) else ""
            pages = [s for s in public or () if url and s["access"] == "full_text" and document_url(s["url"]) == url]
            claimed = _result_numbers(source["locator"])
            web_match = False
            for page in pages:
                numbers = _result_numbers(page["locator"])
                if claimed and numbers and claimed.isdisjoint(numbers):
                    continue
                if len(quote) >= 12 and quote in " ".join(page.get("excerpt", "").split()):
                    web_match = True
                    break
            if not local_match and not web_match:
                source["relation"] = "unverified"
                if not local_text and not pages:
                    source["access"] = "unavailable"
        sources.append(source)
    return sources


def unverified_citations(citations, sources):
    """Report requested papers/locations absent from the recorded full-text evidence."""

    def words(value):
        return " ".join(re.findall(r"[^\W_]+", value.casefold()))

    def same_paper(cite, source):
        if cite.get("title") and words(cite["title"]) == words(source["title"]):
            return True
        identifiers = (source["url"] + " " + source["version"]).casefold()
        return any(
            re.search(re.escape(cite[key].casefold()) + r"(?=$|[\s/?#]|\.pdf\b)", identifiers)
            for key in ("doi", "arxiv")
            if cite.get(key)
        )

    missing = []
    for cite in citations:
        matches = [s for s in sources if s["access"] == "full_text" and same_paper(cite, s)]
        label = cite.get("title") or cite.get("doi") or cite.get("arxiv") or cite.get("authors", "")
        locators = cite.get("locators", [])
        # Require the requested locator itself, even if another result in that paper was found.
        recorded = {loc.casefold() for s in matches for loc in numbered_locators(s["locator"])}
        absent = [loc for loc in locators if loc.casefold() not in recorded]
        if absent:
            missing.append(label + " · " + ", ".join(absent))
        elif not matches:
            missing.append(label)
    return missing
