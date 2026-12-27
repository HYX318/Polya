"""Host-owned articles, immutable draft versions and the editor's exact polish pipeline."""
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

import builds
import polish_review
from tasks import review_context
from tex_index import LABEL, REF, CITE, keys
from workspace import Workspace, must
from . import graph, sources, structure
from .settings import require_model
from .store import digest

# Agents write article fragments, never a preamble, package or BibTeX code.
COMMANDS = set("""
begin end label ref eqref cite emph textit textbf textnormal textrm textup textsc text mathrm mathbf
mathcal mathbb mathsf mathfrak mathit mathop mathbin mathrel mathord operatorname
left right middle Big bigg Bigg big bigl bigr Bigl Bigr biggl biggr Biggl Biggr limits nolimits
displaystyle textstyle scriptstyle scriptscriptstyle substack overset underset atop frac dfrac tfrac
binom dbinom tbinom sqrt overline underline overbrace underbrace hat widehat tilde widetilde bar vec dot ddot
prime partial nabla infty int iint iiint oint sum prod coprod lim liminf limsup min max inf sup arg exp log
ln sin cos tan arctan sinh cosh tanh det dim ker gcd mod bmod pmod equiv le leq leqslant ge geq geqslant
neq ne geqq leqq ll gg lesssim gtrsim prec succ preceq succeq sim simeq approx asymp cong propto
subset subseteq subsetneq supset supseteq supsetneq in notin ni cap cup bigcup bigcap setminus emptyset
varnothing forall exists nexists neg not land lor wedge vee implies iff therefore because to mapsto
longmapsto gets rightarrow leftarrow leftrightarrow longrightarrow longleftarrow longleftrightarrow
Rightarrow Leftarrow Leftrightarrow Longrightarrow Longleftarrow Longleftrightarrow xrightarrow xleftarrow
uparrow downarrow nearrow searrow rightharpoonup hookrightarrow rightsquigarrow cdot cdots dots ldots vdots
ddots ast star circ bullet times div pm mp oplus otimes perp parallel mid vert Vert lvert rvert lVert rVert
langle rangle lceil rceil lfloor rfloor lbrace rbrace top bot triangle bigtriangleup triangleq
alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi varpi rho
varrho sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi
Psi Omega ell Re Im hbar aleph colon qquad quad enspace ldotp notag nonumber qedhere
noindent item smallskip medskip par newline allowbreak intertext
""".split())
ENVIRONMENTS = set("""
equation equation* align align* aligned alignedat multline multline* gather gather* gathered split
cases matrix pmatrix bmatrix vmatrix Vmatrix smallmatrix array enumerate itemize
""".split())
PREAMBLE = r"""\documentclass[11pt,reqno]{amsart}
\usepackage{amsmath,amssymb,amsthm}
\newtheorem{theorem}{Theorem}[section]
\newtheorem{lemma}[theorem]{Lemma}
\theoremstyle{definition}
\newtheorem{definition}[theorem]{Definition}
\newtheorem{assumption}{Assumption}
\theoremstyle{remark}
\newtheorem{remark}[theorem]{Remark}
\numberwithin{equation}{section}
"""
TOKEN = re.compile(r"\\([a-zA-Z@]+|.)|[{}%#]|\\$", re.S)
LABEL_ID = re.compile(r"[a-zA-Z][a-zA-Z0-9:._-]*")


def fragment(value):
    must("^^" not in value and "\x00" not in value and "\x7f" not in value
         and chr(96)*3 not in value, "不允许代码块或 TeX 转义序列。")
    depth, stack = 0, []
    for token in TOKEN.finditer(value):
        command = token[1]
        if command is None:
            must(token[0] in "{}", "正文不能含注释、宏参数或不完整命令。")
            depth += 1 if token[0] == "{" else -1
            must(depth >= 0, "正文括号不匹配。")
        elif len(command) == 1 and not command.isalpha():
            must(command in r"\,;:! ()[]{}|%&#_$/'" + '"', "不允许的 TeX 控制符。")
        else:
            must(command in COMMANDS, "正文包含未授权的 TeX 命令 " + command[:60] + "。")
            if command in {"begin", "end"}:
                match = re.match(r"\s*\{([a-zA-Z*]+)\}", value[token.end():])
                must(match and match[1] in ENVIRONMENTS, "只允许正文数学和列表环境。")
                if command == "begin":
                    stack.append(match[1])
                else:
                    must(stack and stack.pop() == match[1], "正文环境不匹配。")
            if command in {"label", "ref", "eqref", "cite"}:
                match = re.match(r"\s*(?:\[[^\]{}]*\]\s*)?\{([^{}]+)\}", value[token.end():])
                must(match and all(LABEL_ID.fullmatch(k.strip()) for k in match[1].split(",")),
                     "请使用字面标签和引用键。")
    must(depth == 0 and not stack, "正文含未闭合环境或括号。")
    return value.strip()


def plain(value):
    must(not any(c in value for c in "\\{}^~\x00"), "标题或书目元数据中不能有 TeX 命令。")
    return re.sub(r"([&%#_$])", r"\\\1", " ".join(value.split()))


def bibliography(state, cited):
    entries = []
    for key in sorted(cited):
        s = state["sources"][key]
        must(sources.complete_metadata(s), f"文献 {key} 的书目信息不完整，不能写入参考文献。")
        manuscript = s.get("kind") == "local_manuscript"
        note = s["version"]
        if manuscript:
            # A bibliography receipt retained across a rescan cannot replace evidence.
            evidence = next((k for k, item in state.get("evidence", {}).items()
                             if item["source"] == key and item["status"] == "verified"), None)
            must(evidence, f"手稿 {key} 缺少独立核对的证据，不能写入参考文献。")
            graph.usable(state, evidence)
            note = "Local manuscript, undated. " + note
        elif s["doi"]:
            note += ", DOI " + s["doi"]
        elif s["url"] and s["origin"] != "arxiv":
            note += ", " + s["url"]
        if s["origin"] == "arxiv":
            note = "arXiv " + note
        kind = "unpublished" if manuscript else "misc"
        fields = ["author = {" + plain(s["authors"]) + "}", "title = {{" + plain(s["title"]) + "}}"]
        if not manuscript:
            fields.append("year = {" + s["year"] + "}")
        fields.append("note = {" + plain(note) + "}")
        entries.append("@" + kind + "{" + key + ",\n  " + ",\n  ".join(fields) + "\n}\n")
    return "\n".join(entries)


def _preliminaries(blocks):
    for block in blocks:
        env, label, text = block["kind"], block["label"], fragment(block["text"])
        if env == "paragraph":
            must(not label, "说明段落不单独编号。")
            yield text
        else:
            must(env in {"definition", "assumption"} and LABEL_ID.fullmatch(label)
                 and not label.startswith("cl:"), "定义与假设需要独立的字面标签。")
            yield "\n".join([r"\begin{" + env + r"}\label{" + label + "}", text, r"\end{" + env + "}"])


def _front_matter(tex, result):
    """Insert the opening once, without asking the writer to reproduce the body."""
    before, marker, after = tex.partition(r"\maketitle")
    must(marker and marker not in after and r"\begin{abstract}" not in tex, "数学正文的题头已改变。", 409)
    opening = "\n\n".join([r"\begin{abstract}" + "\n" + fragment(result["abstract"]) + "\n" + r"\end{abstract}",
                           marker, r"\section{Introduction}", fragment(result["introduction"])])
    return before + opening + after


def complete(state, tex, result):
    must(state["paper"].get("part") == "body", "缺少可补写摘要和引言的数学正文。")
    verify_paper(state)
    full = _front_matter(tex, result)
    check_document(state, full)
    return full


def headings(tex):
    # Resolve the one host-owned compound heading for a plain text outline.
    return [("Proof of the main theorem" if title.startswith("Proof of Theorem~") else title)
            for title in re.findall(r"^\\section\{(.+)\}$", tex, re.M)]


def assemble(state, result):
    graph.verify_claims(state)
    claims, target = state["claims"], state["target"]
    items = graph.indexed(result["claims"], "稿件命题")
    graph.exact(list(items), claims, "稿件命题")
    cited = set()
    for key, item in items.items():
        c = claims[key]
        text = fragment(item["statement"]) + "\n" + fragment(item["proof"])
        allowed = {graph.usable(state, u["id"])["source"] for u in c["uses"]}
        must(set(keys(CITE, text)) == allowed, "各命题的引用须与已核查文献一致。")
        cited.update(allowed)
        links = {label[3:] for label in keys(REF, text) if label.startswith("cl:")}
        must(links == set(c["depends_on"]), "稿件实际命题引用与证明依赖图不一致。")
    sections = structure.plan(claims, target, result.get("sections", []))
    model = state["brief"].get("model_tex") or state["brief"]["applied"]
    opening = "The model and main results" if model else "Notation and main results"
    parts = [PREAMBLE + r"\title{" + plain(result["title"]) + "}\n" + r"\date{}",
             r"\begin{document}", r"\maketitle", r"\section{" + opening + "}",
             fragment(result["setting"]), *_preliminaries(result.get("preliminaries", []))]

    def statement(k, env):
        parts.append("\n".join([r"\begin{" + env + r"}\label{cl:" + k + "}",
                                items[k]["statement"].strip(), r"\end{" + env + "}"]))

    def proof(k):
        parts.append("\n".join([r"\begin{proof}", items[k]["proof"].strip(), r"\end{proof}"]))

    statement(target, "theorem")
    for section in sections:
        parts.append(r"\section{" + section["title"] + "}")
        if section["lead"].strip():
            parts.append(fragment(section["lead"]))
        for k in section["lemmas"]:
            statement(k, "lemma")
            proof(k)
    if sections:
        parts.append(r"\section{Proof of Theorem~\ref{cl:" + target + "}}")
    proof(target)
    if result["discussion"]:
        parts.append(r"\begin{remark}\label{rem:scope}" + "\n" + fragment(result["discussion"]) +
                     "\n" + r"\end{remark}")
    if cited:
        parts += [r"\bibliographystyle{plain}", r"\bibliography{references}"]
    parts.append(r"\end{document}")
    tex = "\n\n".join(parts) + "\n"
    if "abstract" in result:
        tex = _front_matter(tex, result)
    check_document(state, tex)
    return tex, bibliography(state, cited)


def locked_block(state):
    statement = state["brief"]["target_tex"].strip()
    if not statement:
        return ""
    return "\n".join((r"\begin{theorem}\label{cl:" + state["target"] + "}", statement, r"\end{theorem}"))


def check_document(state, tex):
    must(not re.search(r"[\u3400-\u9fff\uf900-\ufaff]", tex),
         "英文论文中夹有中文说明。请把条件完整写成英文，数学环境只保留相应公式。", 422)
    labels = LABEL.findall(tex)
    must(len(labels) == len(set(labels)) and all(LABEL_ID.fullmatch(k) for k in labels),
         "稿件有重复或无效标签。")
    must(set(keys(REF, tex)) <= set(labels), "稿件含未定义的交叉引用。")
    structure.no_forward_conditions(tex)
    must({k[3:] for k in labels if k.startswith("cl:")} == state["claims"].keys(),
         "稿件没有逐项对应审查过的命题。")
    locked = locked_block(state)
    if locked:
        must(tex.count(locked) == 1, "正文必须保留作者锁定的 target_tex。", 422)
    if state["brief"].get("model_tex"):
        header = r"\begin{theorem}\label{cl:" + state["target"] + "}"
        _, start, body = tex.partition(header)
        statement, end, _ = body.partition(r"\end{theorem}")
        must(start and end, "未找到主定理，无法核对主模型。", 422)
        require_model(state["brief"], statement)
    citations = {graph.usable(state, k)["source"] for k in graph.evidence_ids(state["claims"].values())}
    must(set(keys(CITE, tex)) == citations, "全文含未核查或缺失的引用。")


def save_draft(store, rev, tex, bib, kind):
    base = "versions/%06d-%s-%s" % (rev, kind, digest([tex, bib])[:12])
    files = {base + "/main.tex": store.artifact(base + "/main.tex", tex.encode()),
             base + "/references.bib": store.artifact(base + "/references.bib", bib.encode())}
    return dict(base=base, files=files, kind=kind, digest=digest([tex, bib]))


def read_draft(store, state):
    paper = state["paper"]
    tex, bib = [store.read_artifact(paper["base"] + "/" + f, paper["files"][paper["base"] + "/" + f]).decode()
                for f in ("main.tex", "references.bib")]
    must(paper["digest"] == digest([tex, bib]), "稿件版本冲突。")
    return tex, bib


def stage_workspace(tmp, tex, bib):
    directory = Path(tmp) / "source"
    directory.mkdir()
    (directory / "main.tex").write_bytes(tex.encode())
    (directory / "references.bib").write_bytes(bib.encode())
    ws = Workspace(directory, "research", Path(tmp) / "meta")
    main = next(f["id"] for f in ws.files() if f["path"] == "main.tex")
    return ws, main


def polish(tex, bib, rules, invoke, retries, *, locked=""):
    with TemporaryDirectory(prefix="polya-draft-") as tmp:
        ws, main = stage_workspace(tmp, tex, bib)
        outline = ws.outline(main)
        frozen = ws.freeze(main, outline["revision"],
                           [{"range_id": r["id"]} for r in outline["whole"] if r["path"] == "main.tex"], "polish")
        targets = frozen["targets"]
        for i, target in enumerate(targets):
            target["id"] = f"section-{i+1}"
            if locked and locked in target["text"]:
                start = target["text"].index(locked)
                target["nonprose_ranges"] = sorted([*target.get("nonprose_ranges", []),
                                                    (start, start + len(locked))])
        context = review_context(dict(files={"main.tex": tex}, outline=outline, preferences=rules["preferences"]),
                                 targets, "selected", mode="polish")
        if locked:
            context["files"]["locked-theorem.tex"] = locked
        edits, receipt = polish_review.run(targets, context, "保留全部数学推导、文献和结论强度。",
                                           rules["skill"], invoke, retries=retries)
        if edits:
            must(polish_review.approved(receipt, edits), "未找到当前改动的润色复核记录。")
            ws.apply(frozen, edits)
        return ws.read(main)["text"], dict(edits=edits, receipt=receipt, rules_digest=digest(rules))


def compile_article(tex, bib):
    must("pdflatex" in builds.available_engines(), "请安装 pdfLaTeX 后 resume。")
    if bib:
        must(shutil.which("latexmk") and shutil.which("bibtex"), "有参考文献时需要 latexmk 和 BibTeX。")
    with TemporaryDirectory(prefix="polya-article-") as tmp:
        ws, main = stage_workspace(tmp, tex, bib)
        output = Path(tmp) / "builds"
        result = builds.compile_paper(ws, output, main, "research", "pdflatex")
        warnings = result["warnings"]
        blocking = [w for w in warnings if not w.lower().startswith("underfull")]
        ok = result["status"] == "success" and not result.get("stale") and not blocking
        pdf = (output / main / result["id"] / "output.pdf").read_bytes() if ok else None
        return pdf, {k: result[k] for k in ("status", "warnings", "log", "errors", "source_revision")}


def review_binding(state, audit):
    return digest([state["paper"]["digest"], state["brief"], state["claims"], audit])


def verify_paper(state):
    graph.verify_claims(state)
    paper = state["paper"]
    audit = paper.get("math", {})
    must(audit.get("digest") == paper["digest"] and
         audit.get("binding") == review_binding(state, audit.get("audit")) and
         graph.covers_model(state, audit["audit"]) and
         graph.verify_review(audit["audit"], state["claims"], graph.evidence_ids(state["claims"].values()),
                             state["brief"]["cases"]),
         "缺少对应全文版本的独立数学审查。")
    if paper.get("part") in {"body", "article"}:
        presentation = audit["audit"].get("presentation", {})
        must(presentation.get("issues") == [] and all(presentation.get(k, "").strip()
             for k in ("headings", "notation", "statements", "proofs")),
             "缺少对应版本的正文结构审查或仍有未解决的写作问题。")
    if paper["kind"] == "polished":
        p = paper["polishing"]
        must(paper["polish_binding"] == digest([paper["parent"], paper["digest"], p]) and
             (bool(p["edits"]) == (paper["parent"] != paper["digest"])) and
             (not p["edits"] or polish_review.approved(p["receipt"], p["edits"])),
             "独立润色复核与稿件改动不匹配。")

