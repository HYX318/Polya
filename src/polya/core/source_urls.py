"""Compare source-document links while retaining the original links for readers."""

import re
from urllib.parse import urlsplit

_ARXIV_PDF = re.compile(r"(/pdf/(?:\d{4}\.\d{4,5}|[a-zA-Z.-]+/\d{7})(?:v\d+)?)(?:\.pdf)?")


def document_url(url):
    """Return a document identity for evidence checks, keeping versions and queries."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if parts.scheme not in ("http", "https"):
        return url
    path = parts.path.rstrip("/")
    is_pdf = path.lower().endswith(".pdf")
    if parts.netloc.lower() in ("arxiv.org", "www.arxiv.org", "export.arxiv.org"):
        match = _ARXIV_PDF.fullmatch(path)
        if match:
            path = match[1]
            is_pdf = True
    fragment = parts.fragment
    if is_pdf and re.fullmatch(r"page=\d+(?:&.*)?", fragment, re.I):
        fragment = ""
    return parts._replace(path=path, fragment=fragment).geturl()
