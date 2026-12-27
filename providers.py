"""Read-only review providers. Only the public-source lookup has a search tool."""
from datetime import datetime, timezone
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
import time
import unicodedata

from model_config import api_settings
from review import STR, array, choice, obj, validate
from source_urls import document_url
from tex_index import CITE

ALLOW_EMPTY = {"type": "string", "minLength": 0}
ISSUE = obj(target_id=STR, kind=choice("question", "note", "optional"), headline=STR,
            category=STR, severity=choice("P0", "P1", "P2", "P3", "P4"),
            reason=STR, suggestion=ALLOW_EMPTY, impact=STR, evidence_ids=array(STR))
SOURCE = obj(id=STR, target_id=STR, title=STR, url=ALLOW_EMPTY, locator=ALLOW_EMPTY, version=ALLOW_EMPTY,
             mapping=STR, excerpt=ALLOW_EMPTY, access=choice("full_text", "abstract", "unavailable"),
             relation=choice("direct", "adapt", "related", "no_match", "unverified"))
CANDIDATE = obj(target_id=STR, before=STR, after=ALLOW_EMPTY, reason=STR, impact=STR,
                strength=choice("preserved", "changed", "uncertain"), group=STR,
                issue_ids=array(STR), evidence_ids=array(STR))
BASE = dict(summary=STR, issues=array(ISSUE))
SCHEMAS = {
    "polish": obj(edits=array(obj(id=STR, text=STR))),
    "search": obj(summary=STR, queries=array(STR), sources=array(SOURCE),
                  search=choice("searched", "partial", "unavailable")),
    "literature": obj(**BASE, sources=array(SOURCE)),
    "architect": obj(**BASE, dependencies=array(obj(target_id=STR, claim_id=STR, reason=STR,
                      kind=choice("premise", "adapted_proof_step")))),
    "referee": obj(**BASE),
    "writing": obj(**BASE, candidates=array(CANDIDATE)),
    "editor": obj(**BASE, candidates=array(CANDIDATE)),
    "verifier": obj(**BASE, decision=choice("clear", "open", "revise"),
                    resolutions=array(obj(id=STR, verdict=choice("resolved", "open", "revise"), reason=STR)),
                    patches=array(obj(id=STR, verdict=choice("verified", "blocked", "decision"), reason=STR))),
}
PUBLIC_TERMS = (
    "intermediate value theorem", "mean value theorem", "local uniform convergence",
    "uniform convergence", "compactness", "fixed point", "monotone semiflows",
    "travelling wave", "traveling wave", "propagating terrace", "monotone systems",
    "Leslie-Gower", "integrodifference", "reaction-diffusion", "Banach space",
    "comparison principle", "Arzelà–Ascoli", "bistable", "counter-propagation",
    "spectral radius", "convolution", "strong stability", "partial order",
    "nonlinear functional analysis", "continuous function"
)
DISABLE = ("shell_tool", "unified_exec", "view_image", "multi_agent", "apps", "plugins",
           "browser_use", "computer_use", "hooks", "code_mode", "multi_agent_v2", "memories")
REQUIRED = ("--ephemeral", "--ignore-user-config", "--ignore-rules", "--strict-config",
            "--output-schema", "--output-last-message", "--json", "--skip-git-repo-check")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def public_terms(files):
    """Never send private paths, author instructions or manuscript sentences to web search."""
    content = "\n".join(files.values())
    terms = [term for term in PUBLIC_TERMS if term.casefold() in content.casefold()]
    dois = {_doi_value(m[1]) for m in _DOI.finditer(content)}
    return (terms + sorted(dois))[:24]


_LOCATOR_KIND = (r"\b(?:Theorems?|Thms?|Corollary|Corollaries|Cors?|Lemmas?|Lemmata|Lems?|"
                 r"Propositions?|Props?|Definitions?|Defs?|Sections?|Secs?)")
_LOCATOR_NUMBER = r"(?:[A-Z]\.\d+(?:\.\d+)*|\d+(?:\.\d+)*[a-z]?)\b"
_LOCATOR_JOIN = r"(?:[\s~]*,[\s~]*(?:(?:and|or)[\s~]+)?|[\s~]+(?:and|or)[\s~]+)"
_LOCATOR_GROUP = (rf"({_LOCATOR_KIND})(?:\.(?:[\s~]|\\,)*|(?:[\s~]|\\,)+)"
                  rf"({_LOCATOR_NUMBER}(?:{_LOCATOR_JOIN}{_LOCATOR_NUMBER})*)")
_LOCATOR = re.compile(_LOCATOR_GROUP, re.I)
_LOCATOR_SET = rf"{_LOCATOR_GROUP}(?:{_LOCATOR_JOIN}{_LOCATOR_GROUP})*"
_BEFORE_CITE = re.compile(_LOCATOR_SET + r"(?:[\s~]+(?:of|in|from))?[\s~]*$", re.I)
_AFTER_CITE = re.compile(r"[\s~]*[,;(][\s~]*" + _LOCATOR_SET, re.I)
_LOCATOR_NAMES = {"the": "Theorem", "thm": "Theorem", "cor": "Corollary", "lem": "Lemma",
                  "pro": "Proposition", "def": "Definition", "sec": "Section"}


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
        note = text[match.start():match.start(1)]
        before = text[max(0, match.start() - 240):match.start()]
        after = text[match.end():match.end() + 240]
        prefix = _BEFORE_CITE.search(before)
        suffix = _AFTER_CITE.match(after)
        parts = [prefix[0] if prefix else "", note]
        if suffix:
            # In "\cite{A}, Lemma 2 of \cite{B}", the lemma belongs to B.
            tail = re.sub(r"^[\s~]*(?:(?:of|in|from)[\s~]+)?", "", after[suffix.end():], flags=re.I)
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
_NONPUBLIC = re.compile(r"\b(?:unpublished|in\s*prep(?:aration)?|submitted|under review|private|draft|"
                        r"personal communication|confidential|not for distribution|manuscript in progress|"
                        r"internal report|forthcoming|to appear|preprint)\b|"
                        r"未发表|未公开|私人通讯|内部稿", re.I)
_ACCENTS = {"'": "\u0301", chr(96): "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303",
           "=": "\u0304", ".": "\u0307", "c": "\u0327", "v": "\u030c", "H": "\u030b"}


def _doi_value(value):
    value = value.rstrip(".,;")
    while value.endswith(")") and value.count(")") > value.count("("):
        value = value[:-1]
    return value


def _bib_text(value, limit):
    value = re.sub(r"""\\(['\x60^"~=.]|[cvH](?=\s|\{))\s*\{?([A-Za-z])\}?""",
                   lambda m: m[2] + _ACCENTS[m[1]], value)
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
    formatted = re.match(r"(.+?)(?:,\s*|\.\s+)(?:\\(?:emph|textit)\s*\{|\{\\(?:em|it)\s+)"
                         r"([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}", body)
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
            if (opening == "{" and depth == 0 or opening == '"' and symbol == '"' and depth == 0
                    or opening not in '{"' and symbol in ",})"):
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
        published = bib[1].lower() in ("article", "book", "inbook", "incollection", "inproceedings",
                                        "proceedings", "conference", "phdthesis", "mastersthesis")
        private = bib[1].lower() == "unpublished" or _NONPUBLIC.search(
            " ".join(fields.get(k, "") for k in ("title", "note", "howpublished", "journal", "publisher",
                                                 "status", "pubstate")))
    else:
        body = " ".join(entry[item.end():].strip().split())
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


def _probe(binary, *args):
    result = subprocess.run([binary, *args], capture_output=True, timeout=5, encoding="utf8",
                            errors="replace")
    return result.returncode, (result.stdout + result.stderr).strip()


@lru_cache(maxsize=1)
def _capabilities(binary, period):
    info = dict(available=False, logged_in=False, version=None, search=False, reason="", flags=[])
    if not binary:
        info["reason"] = "未找到 codex。请安装 Codex CLI 并运行 codex login。"
        return info
    try:
        _, version = _probe(binary, "--version")
        info["version"] = next((s for s in version.splitlines() if s.startswith("codex-cli")), "codex")
        _, help_exec = _probe(binary, "exec", "--help")
        _, help_cli = _probe(binary, "--help")
        code, flags = _probe(binary, "features", "list")
        info["flags"] = [flag for flag in DISABLE if re.search(r"^" + flag + r"\s", flags, re.M)]
        code_login, _ = _probe(binary, "login", "status")
        info["logged_in"] = code_login == 0
        info["search"] = "--search" in help_cli
        if (code or any(x not in help_exec for x in REQUIRED) or "shell_tool" not in info["flags"]
                or "--no-daemon" not in help_cli):
            info["reason"] = "当前 CLI 缺少隔离执行或结构化输出参数。请更新 codex。"
        elif not info["logged_in"]:
            info["reason"] = "Codex 尚未登录。请在终端运行 codex login。"
        else:
            info["available"] = True
    except (OSError, subprocess.SubprocessError):
        info["reason"] = "无法探测 Codex CLI。请检查可执行文件及登录状态后重试。"
    return info


def capabilities(provider="codex"):
    if provider == "openai":
        try:
            model, _ = api_settings()
        except ValueError as exc:
            return dict(available=False, logged_in=False, version="", search=False, reason=str(exc), flags=[])
        available = bool(os.environ.get("OPENAI_API_KEY", "").strip())
        return dict(available=available, logged_in=False, version=model, search=available,
                    reason="" if available else "请在 .env 或启动环境中设置 OPENAI_API_KEY。", flags=[])
    return _capabilities(shutil.which("codex"), int(time.monotonic() / 15)).copy()


class Cancelled(Exception):
    pass


def cli_activity(stdout):
    usage, queries, opened = None, [], set()
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "turn.completed":
            usage = event.get("usage")
        item = event.get("item")
        if event.get("type") != "item.completed" or not isinstance(item, dict) or item.get("type") != "web_search":
            continue
        action = item.get("action")
        if not isinstance(action, dict):
            continue
        if action.get("type") == "search":
            terms = action.get("queries")
            if not isinstance(terms, list) or not terms:
                terms = [action.get("query") or item.get("query")]
            queries.extend(q.strip() for q in terms if isinstance(q, str) and q.strip())
        elif action.get("type") in ("open_page", "open", "find_in_page"):
            urls = [action.get("url")]
            results = item.get("results")
            if isinstance(results, list):
                pages = [r for r in results if isinstance(r, dict) and not r.get("error")]
                if not pages:
                    continue
                # Page actions can use a lookup reference. The tool's returned
                # page URL can identify the PDF even if the action URL does not.
                page_urls = [p["url"] for p in pages if isinstance(p.get("url"), str)]
                if page_urls:
                    urls = page_urls
            opened.update(document_url(url) for url in urls
                          if isinstance(url, str) and url.startswith(("https://", "http://")))
    return usage, list(dict.fromkeys(queries)), opened


def isolated_codex_command(binary, flags, schema, output, *, search=False, overrides=(), options=()):
    """One fresh, tool-restricted CLI turn. Callers supply their own auth and environment."""
    cmd = [binary, "--no-daemon", "-a", "never"]
    for flag in flags:
        cmd.extend(("--disable", flag))
    # The model receives its immutable document packet via stdin. Even a newly introduced
    # tool that accesses the filesystem gets read access to the disposable directory only.
    for config in ('default_permissions="polya"', 'permissions.polya.filesystem={":workspace_roots"="read"}',
                   'permissions.polya.network.enabled=false', 'project_doc_max_bytes=0',
                   'mcp_servers={}', 'shell_environment_policy.inherit="none"',
                   'web_search="live"' if search else 'web_search="disabled"', *overrides):
        cmd.extend(("-c", config))
    cmd += ["exec", "--ephemeral", "--ignore-user-config", "--ignore-rules", "--strict-config",
            "--skip-git-repo-check", "--json", "--output-schema", str(schema),
            "--output-last-message", str(output), *options, "-"]
    return cmd


def executable_call(role, prompt, cancelled: Event, timeout=300, *, output_schema=None):
    info = capabilities()
    if not info["available"]:
        raise RuntimeError(info["reason"])
    with TemporaryDirectory(prefix="polya-role-") as directory:
        root = Path(directory)
        schema, output = root / "schema.json", root / "response.json"
        spec = output_schema if output_schema is not None else SCHEMAS[role]
        schema.write_text(json.dumps(spec), encoding="utf8")
        binary = shutil.which("codex")
        cmd = isolated_codex_command(binary, info["flags"], schema, output, search=role == "search")
        env_keys = ("HOME", "PATH", "CODEX_HOME", "OPENAI_API_KEY", "SSL_CERT_FILE", "LANG",
                    "TMPDIR", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY")
        env = {key: os.environ[key] for key in env_keys if key in os.environ}
        with subprocess.Popen(cmd, cwd=root, env=env, start_new_session=True, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            deadline = time.monotonic() + timeout
            payload = prompt.encode()
            try:
                while True:
                    if cancelled.is_set():
                        raise Cancelled()
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Codex 调用超时，可缩小选区后重试。")
                    try:
                        stdout, stderr = proc.communicate(input=payload, timeout=0.25)
                        break
                    except subprocess.TimeoutExpired:
                        payload = None
            finally:
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.communicate()
        if proc.returncode != 0 or not output.exists():
            # Never copy raw CLI stderr/stdout into a report. It can include prompt or credentials.
            lower = (stderr[-32000:] + stdout[-12000:]).decode(errors="replace").lower()
            if any(s in lower for s in ("operation not permitted", "permission denied", "read-only file system")):
                hint = "当前运行环境限制了 CLI 的文件或网络访问，请从本地终端启动服务后重试。"
            elif any(s in lower for s in ("unauthorized", "401", "login")):
                hint = "请检查 Codex 登录状态。"
            elif any(s in lower for s in ("connect", "network", "stream", "dns")):
                hint = "请检查模型服务网络连接后重试。"
            else:
                hint = "请检查 codex --version、账户额度及配置。"
            kind = {"polish": "润色稿", "polish_review": "润色复核结果"}.get(role, "报告")
            raise RuntimeError(f"Codex 未返回有效{kind}（退出码 {proc.returncode}）。{hint}")
        result = json.loads(output.read_text(encoding="utf8"))
        validate(result, spec)
        usage, observed_queries, opened = cli_activity(stdout)
        if role == "search":
            result["queries"] = observed_queries
            if not observed_queries and not opened:
                result.update(search="unavailable", sources=[],
                              summary="CLI 未提供实际检索事件，本次没有可核实的在线结果。")
            else:
                for source in result["sources"]:
                    if document_url(source["url"]) not in opened and source["access"] == "full_text":
                        source.update(access="unavailable", relation="unverified")
        return result, usage


def demo_call(role, packet, cancelled):
    if cancelled.wait(0.08):
        raise Cancelled()
    if role == "polish":
        from polishing import demo_edits
        return demo_edits(packet), None
    targets = packet["targets"]
    result = {"summary": "离线演示只运行固定样例规则，数学结论须独立核查。", "issues": []}
    order_example = next((t for t in targets if r"$u_-(R)\le u_+(-R)$" in t["text"]
                          and r"$a_n+R\le b_n-R$" in t["text"]), None)
    if role == "architect":
        result["dependencies"] = []
        if order_example:
            result["summary"] = ("此示例先固定 R，利用单调性比较两个平移位置，再依次取 n 和 R 的极限。"
                                 "这一步给出内端点序关系的方向。")
            if any(c["id"] == "rem:limits" for c in packet["context"].get("outline", {}).get("claims", [])):
                result["dependencies"].append(dict(target_id=order_example["id"], claim_id="rem:limits",
                      kind="premise", reason="最后取两端极限用到有界单调函数的单侧极限存在。"))
    if role == "referee" and order_example:
        result["summary"] = "示例中先在固定位置取极限，然后才让 R 趋于无穷；应保留这一顺序及非严格不等号。"
    if role == "literature":
        result.update(sources=[], summary="离线演示没有检索外部原文，来源适用性待核。")
    if role in ("editor", "writing"):
        before = "It is clear that the sequence is bounded."
        result["candidates"] = [dict(target_id=t["id"], before=before, after="The sequence is bounded.",
                                reason="删去句首评价，保留有界性断言。", impact="不改变数学内容。",
                                strength="preserved", group="none", issue_ids=[], evidence_ids=[])
                                for t in targets if t["text"].count(before) == 1]
        result["summary"] = ("示例证明中可删去句首评价，保留其余推导。" if result["candidates"]
                             else "当前选区未命中离线示例的固定句型。")
    if role == "editor" and order_example:
        result["summary"] += (" 固定 R 的比较给出下游命题所用的非严格序，应保留。"
                              "本次演示没有外部原文，能否直接引用仍待核实。")
    if role == "verifier":
        if packet.get("mode") == "language_flow":
            result["summary"] = "已按示例规则比较原句和候选句的含义。"
        result.update(decision="clear", resolutions=[dict(id=i["id"], verdict="resolved",
                         reason="离线演示的固定裁决。") for i in packet["objections"]],
                      patches=[dict(id=p["id"], verdict="verified", reason="前后均断言序列有界。")
                               for p in packet["candidates"]])
    return result, None
