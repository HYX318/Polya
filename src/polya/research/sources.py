"""Explicitly selected originals, bounded public search, and page-bound evidence."""

import json
import re
import time
import unicodedata
from pathlib import Path
from urllib import error, parse, request
from xml.etree import ElementTree

from polya.core.errors import Problem, must
from polya.core.storage import digest, now
from polya.manuscript import pdf_reference
from polya.manuscript.analysis import masked
from polya.research import lookup, tex_locator
from polya.research.settings import IDENTIFIER

ARXIV = re.compile(r"(?:\d{4}\.\d{4,5}|[a-zA-Z.-]+/\d{7})v\d+")
DOI = re.compile(r"10\.\d{4,9}/[a-zA-Z0-9._;()/:+-]+")
META = ("id", "title", "authors", "version", "year", "doi", "url", "origin")
PAGE_LIMIT = 30000
LOCAL_FORMATS = {".pdf", ".txt", ".tex", ".md"}


def purpose(source, brief):
    """An explicit author choice overrides a model pointer in the brief."""
    if source.get("purpose") in ("model", "reference"):
        return source["purpose"]
    name = source.get("filename", "")
    if name.lower().endswith(".tex") and source.get("origin") == "local":
        pointer = r"(?<![a-z0-9_.-])" + re.escape(name) + r"(?![a-z0-9_-])"
        gap = r"[^。！？；\n]{0,55}"
        model = r"(?:模型|(?<![a-z])model(?![a-z]))"
        for field in ("goal", "background", "topic"):
            if re.search(f"{pointer}{gap}{model}|{model}{gap}{pointer}", brief.get(field, ""), re.I):
                return "model"
    return "reference"


def mark_models(state):
    for doc in state["sources"].values():
        if purpose(doc, state["brief"]) == "model":
            doc["purpose"] = "model"


def local_tex_copy(source):
    """A local TeX original without a catalogue identity or a supplied date."""
    path = source.get("original", "")
    return bool(
        source.get("origin") == "local"
        and source.get("access") == "full_text"
        and path.endswith(".tex")
        and re.fullmatch(r"[0-9a-f]{64}", source["files"].get(path, ""))
        and not any(source.get(k) for k in ("year", "doi", "url"))
    )


def manuscript_header(source, cover):
    """Match literal author and title declarations. Never infer a year from the file."""
    if not local_tex_copy(source):
        return False
    header = re.split(r"\\begin\s*\{document\}|\\maketitle\b", masked(cover), maxsplit=1)[0]
    if re.search(r"\\date\b(?!\s*\{\s*\})", header) or re.search(
        r"\\(?:doi|journal|published|received|accepted|arxiv)\b", header, re.I
    ):
        return False

    # Reject ambiguous, nested or missing declarations rather than matching
    # a surname or a title somewhere in the body or a bibliography.
    def declarations(name):
        command = r"(?<!\\)\\" + name + r"\b"
        values = re.findall(command + r"\s*(?:\[[^\]]*\]\s*)?\{([^{}]*)\}", header)
        return values if len(values) == len(re.findall(command, header)) else []

    titles = [" ".join(v.split()) for v in declarations("title")]
    authors = [" ".join(name.split()) for v in declarations("author") for name in re.split(r"\\and\b", v)]
    return (
        titles == [source["title"]]
        and bool(source["title"].strip())
        and bool(authors)
        and all(authors)
        and " and ".join(authors) == source["authors"]
    )


def complete_metadata(source):
    if not all(source[k].strip() for k in ("title", "authors", "version")) or source["version"] == "Crossref metadata":
        return False
    if source.get("kind") == "local_manuscript":
        receipt = source.get("metadata_receipt", {})
        return bool(
            local_tex_copy(source)
            and receipt.get("reading_call")
            and receipt.get("review_call")
            and receipt.get("original_sha256") == source["files"][source["original"]]
        )
    return bool(re.fullmatch(r"[0-9]{4}", source["year"]))


def local_id(docs):
    """Give local material a citation key without disclosing the author's filename."""
    used = {key.casefold() for key in docs}
    return next(f"Local{i}" for i in range(1, len(used) + 2) if f"local{i}" not in used)


def record(
    key,
    title,
    authors,
    year,
    version,
    *,
    url="",
    doi="",
    origin="local",
    required=False,
    allow_api=False,
    local_file=False,
):
    must(key and IDENTIFIER.fullmatch(key), "请填写有效文献 ID。上传本地原文时可留空。")
    must(not year or re.fullmatch(r"[0-9]{4}", year), "如填写出版年份，请使用四位数字。")
    must(
        local_file or (title.strip() and authors.strip() and version.strip() and year),
        "仅登记链接时，请填写题名、作者、年份和版本。",
    )
    must(not doi or DOI.fullmatch(doi), "请填写 DOI 本身，无法核对时留空。")
    if url:
        try:
            parts = parse.urlsplit(url)
            valid = (
                parts.scheme == "https"
                and parts.hostname
                and not parts.username
                and not parts.password
                and not parts.query
                and not parts.fragment
            )
        except ValueError:
            valid = False
        must(valid and not re.search(r"[\s\\<>]", url), "请提供无私密参数的公开 HTTPS 文献链接。")
    return dict(
        id=key,
        title=title.strip(),
        authors=authors.strip(),
        year=year,
        version=version.strip(),
        url=url or ("https://doi.org/" + doi if doi else ""),
        doi=doi,
        origin=origin,
        required=required,
        allow_api=allow_api,
        files={},
        access="unavailable",
        added=now(),
    )


def attach(store, source, raw, suffix, filename=None):
    must(suffix in LOCAL_FORMATS, "只接受 PDF 和 UTF-8 文本原文。")
    if suffix == ".pdf":
        pages = {f"pdf:{num}": text for num, text in pdf_reference.extract_pages(raw).items()}
    else:
        must(raw and len(raw) <= pdf_reference.MAX_TEXT_BYTES, "文本原文不能为空或超过 1 MiB。")
        try:
            pages = {f"text:{n}": p.strip() for n, p in enumerate(raw.decode("utf8").split("\f"), 1) if p.strip()}
        except UnicodeError:
            raise Problem(422, "请提供 UTF-8 文本原文。") from None
    must(pages and all("\x00" not in p for p in pages.values()), "无可读的文献正文。")
    base = "sources/" + digest(raw)
    # Keep the original bytes as well as the exact extracted page text.
    original = base + "/original" + suffix
    extracted = json.dumps(pages, ensure_ascii=False, indent=2).encode()
    index = base + "/" + digest(extracted) + ".json"
    files = {original: store.artifact(original, raw), index: store.artifact(index, extracted)}
    doc = dict(source, files=files, original=original, pages=index, access="full_text", added=now())
    if filename:
        doc["filename"] = filename  # local label only, excluded from META
    return doc


def index_refs(store, state, files):
    """Attach readable originals to R1. A failed extraction leaves the user's copy intact."""
    seen = set()
    for ref, (name, raw) in zip(state["refs"], files):
        suffix = Path(name).suffix.lower()
        if suffix not in LOCAL_FORMATS or ref["sha256"] in seen:
            continue
        key = local_id(state["sources"])
        doc = record(key, "", "", "", "", local_file=True)
        try:
            state["sources"][key] = attach(store, doc, raw, suffix, name)
        except Problem as exc:
            if exc.status not in {400, 422}:
                raise
            ref["error"] = str(exc)
        else:
            seen.add(ref["sha256"])
    mark_models(state)


def local(store, source, filename):
    path = Path(filename).expanduser()
    must(
        path.is_file() and not path.is_symlink() and path.stat().st_size <= pdf_reference.MAX_PDF_BYTES,
        "只允许指定单个独立的普通文献文件，最大 32 MiB。",
    )
    return attach(store, source, path.read_bytes(), path.suffix.lower(), path.name)


def readable(source):
    return source["access"] == "full_text" and source["allow_api"]


def metadata(source):
    data = {k: source[k] for k in META}
    if source.get("kind") == "local_manuscript":
        data["kind"] = source["kind"]
    return data


def identity_checks(source, pages):
    """Do not trust an 'identity: match' verdict on an unrelated original."""

    def normal(value):
        return "".join(c for c in unicodedata.normalize("NFKD", value).casefold() if c.isalnum())

    cover = "\n".join(list(pages.values())[:2])[:16000]
    text = normal(cover)
    surnames = []
    for name in re.split(r"\s+and\s+|;", source["authors"], flags=re.I):
        if name.strip():
            surnames.append(normal(name.split(",")[0] if "," in name else name.split()[-1]))
    title = normal(source["title"])
    doi = source["doi"].casefold()
    doi_found = doi and doi in re.sub(r"\s+", "", cover).casefold()
    return dict(
        title=bool(title and title in text),
        authors=bool(surnames and all(surname and surname in text for surname in surnames)),
        doi="visible"
        if doi_found
        else "not_supplied"
        if not doi
        else "arxiv_record"
        if source["origin"] == "arxiv"
        else "unconfirmed",
        version_source="versioned_arxiv_pdf" if source.get("fetched") else "author_metadata",
    )


def evidence_digest(source, item):
    return digest([metadata(source), source["files"], {k: v for k, v in item.items() if k != "seal"}])


def pages_for(store, source):
    must(readable(source), "原文缺失或尚未授权发给 API。请使用 add-source 并核对 --allow-api。")
    return local_pages(store, source)


def local_pages(store, source):
    """The author can inspect extracted pages before granting any API access."""
    name = source["pages"]
    return json.loads(store.read_artifact(name, source["files"][name]))


def saved_reading(store, source, call_id):
    """Read a successful literature response bound to this exact original and index."""
    row = store.db.execute(
        "SELECT revision,subject,result,result_digest FROM calls "
        "WHERE id=? AND role='literature' AND status='ok' AND cost_nano IS NOT NULL",
        (call_id,),
    ).fetchone()
    if not row or not row["result"]:
        return None
    must(digest(row["result"].encode()) == row["result_digest"], "当次研读返回的校验值不符。", 409)
    previous = store.load(row["revision"])[1]["sources"].get(source["id"])
    must(
        previous and readable(previous) and all(previous[k] == source[k] for k in ("original", "pages", "files")),
        "原件或页文本与当次研读版本不符。",
        409,
    )
    return row["subject"], json.loads(row["result"])


def passages(pages):
    """Keep physical PDF numbering intact. A text segment never becomes a PDF page."""
    block, size = {}, 0
    for name, text in pages.items():
        for start in range(0, len(text), PAGE_LIMIT):
            part = text[start : start + PAGE_LIMIT]
            if size + len(part) > PAGE_LIMIT:
                yield block
                block, size = {}, 0
            block[name] = part
            size += len(part)
    if block:
        yield block


def quote_position(pages, page, quote):
    must(page in pages, "定位失败，指定页不在研读文本中。")
    must(16 <= len(quote.strip()) <= 1200, "定位失败，逐字引文应为 16 至 1200 个字符。")
    text = pages[page]
    start = text.find(quote)
    must(start >= 0, "定位失败，指定页没有完全相同的连续引文。请逐字核对空格、换行和符号。")
    must(text.find(quote, start + 1) < 0, "定位失败，逐字引文在指定页出现多次。")
    return start


def excerpt(store, source, page, quote):
    pages = pages_for(store, source)
    start = quote_position(pages, page, quote)
    text = pages[page]
    return text[max(0, start - 3000) : start + len(quote) + 3000]


def locate(source, pages, finding):
    page, quote, locator = (finding[k] for k in ("page", "quote", "locator"))
    start = quote_position(pages, page, quote)
    text, locator = pages[page], locator.strip()
    must(len(locator) >= 3, "定位失败，定位短语过短。")
    kind = None
    if source["original"].lower().endswith(".tex"):
        kind = tex_locator.check(text, start, start + len(quote), locator)
    if not kind:
        must(locator in text, "定位失败，指定页没有完整的定位短语，现有规则也无法解析该定位格式。")
        must(
            locator in text[max(0, start - 3000) : start + len(quote) + 3000],
            "引文与定位处相距过远，无法从同一段原文核对。",
        )
    return dict(
        finding,
        source=source["id"],
        start=start,
        end=start + len(quote),
        locator_kind=kind or "literal",
        original_sha256=source["files"][source["original"]],
        status="unverified",
    )


def locate_reading(source, block, pages, finding):
    """Require the quote and locator in both the reading packet and the full page."""
    located = locate(source, block, finding)
    page = finding["page"]
    return located if block[page] == pages[page] else locate(source, pages, finding)


def raw_evidence(store, state, item):
    """No other agent's interpretation, verdict or assessment travels with a review."""
    source = state["sources"][item["source"]]
    must(item["original_sha256"] == source["files"].get(source.get("original")), "引用原文版本已改变。")
    page, quote = item["page"], item["quote"]
    raw = dict(
        id=item["id"],
        source=metadata(source),
        page=page,
        quote=quote,
        locator=item["locator"],
        text=excerpt(store, source, page, quote),
    )
    if "comparison_windows" in item:
        pages = pages_for(store, source)
        pair = lookup.slices(pages, item["comparison_windows"])
        must(lookup.adjacent(pages, pair) and quote in pair.get(page, ""), "跨页原文与定位不符。", 409)
        raw["adjacent_pages"] = {k: v for k, v in pair.items() if k != page}
    return raw


def require_access(source):
    key = source["id"]
    if source["files"]:
        return (
            f"原文 {key} 未获 API 使用许可。如有权分享，请在资料页授权，"
            f"或使用 add-source --id {key} --replace --allow-api。"
        )
    return (
        f"缺少原文，{key} {source['authors']}，{source['title']} "
        f"({source['year']}, {source['version']}) {source['url']}。请通过合法权限取得文件后使用 "
        f"add-source --id {key} --file 路径 --allow-api。"
    )


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, limit):
    """Only host-constructed URLs. Never follow a returned or model-suggested URL."""
    parts = parse.urlsplit(url)
    must(
        parts.scheme == "https" and parts.netloc in {"api.crossref.org", "export.arxiv.org", "arxiv.org"},
        "未授权的检索地址。",
    )
    opener = request.build_opener(NoRedirect())
    req = request.Request(url, headers={"User-Agent": "Polya-local-research/1.0"})
    try:
        with opener.open(req, timeout=25) as stream:
            data = stream.read(limit + 1)
            must(data and len(data) <= limit, "公开来源返回内容为空或过大。")
            return data
    except error.HTTPError as exc:
        raise Problem(503, f"公开来源 HTTP {exc.code}，未跟随跳转或绕过访问限制。") from None
    except (OSError, ValueError):
        raise Problem(503, "无法连接公开来源，请检查网络或使用合法取得的本机原文。") from None


def search(provider, query, count):
    must(provider in {"arxiv", "crossref"}, "未配置的公开来源。")
    if provider == "arxiv":
        words = " AND ".join("all:" + term for term in query.split())
        url = "https://export.arxiv.org/api/query?" + parse.urlencode(
            {"search_query": words, "start": 0, "max_results": count}
        )
    else:
        url = "https://api.crossref.org/works?" + parse.urlencode({"query.bibliographic": query, "rows": count})
    data = fetch(url, 2 << 20)
    result = []
    try:
        if provider == "arxiv":
            must(b"<!" not in data.upper().replace(b"<!--", b""), "公开索引含无法处理的 XML 声明。")
            for entry in ElementTree.fromstring(data).findall("{*}entry")[:count]:
                tag = entry.findtext("{*}id").split("/abs/")[-1]
                must(ARXIV.fullmatch(tag), "arXiv 没有返回可核对的版本编号。")
                authors = " and ".join(x.text for x in entry.findall("{*}author/{*}name"))
                title = " ".join(entry.findtext("{*}title").split())
                doi = entry.findtext("{*}doi", "")
                result.append(
                    record(
                        "ar" + digest(tag)[:12],
                        title,
                        authors,
                        entry.findtext("{*}updated")[:4],
                        tag,
                        url="https://arxiv.org/abs/" + tag,
                        doi=doi,
                        origin=provider,
                        allow_api=True,
                    )
                )
        else:
            for item in json.loads(data)["message"]["items"][:count]:
                names = [
                    " ".join(filter(None, [a.get("given"), a.get("family") or a.get("name")]))
                    for a in item.get("author", [])
                ]
                doi = item.get("DOI", "")
                dates = item.get("issued", {}).get("date-parts")
                year = str(dates[0][0]) if dates and dates[0] else ""
                if not (item.get("title") and any(names) and DOI.fullmatch(doi) and re.fullmatch(r"\d{4}", year)):
                    continue
                result.append(
                    record(
                        "cr" + digest(doi.lower())[:12],
                        item["title"][0],
                        " and ".join(names),
                        year,
                        "Crossref metadata",
                        doi=doi,
                        origin=provider,
                        allow_api=True,
                    )
                )
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, ElementTree.ParseError):
        raise Problem(503, "未能解析公开索引，不能当作没有检索结果。") from None
    return dict(provider=provider, query=query, url=url, at=now(), ids=[r["id"] for r in result]), result


def download(store, source):
    tag = source["version"]
    must(source["origin"] == "arxiv" and ARXIV.fullmatch(tag), "只能获取已检索的具体 arXiv 版本。")
    url = "https://arxiv.org/pdf/" + tag
    data = fetch(url, pdf_reference.MAX_PDF_BYTES)
    return dict(attach(store, source, data, ".pdf"), fetched=url)


def throttle(last_request):
    # One synchronous arXiv connection, at least three seconds between requests.
    if last_request:
        delay = last_request + 3.1 - time.time()
        if delay > 0:
            time.sleep(min(delay, 3.1))
