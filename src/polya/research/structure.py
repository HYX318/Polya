"""Article structure for the restricted LaTeX emitted by the research writer."""

import re
import unicodedata

from polya.core.errors import must
from polya.manuscript.analysis import masked
from polya.manuscript.tex_index import LABEL, REF, keys
from polya.research import graph

# The host supplies these sections. A mathematical reader still needs to check
# that an admissible title names the actual subject of the enclosed lemmas.
_RESERVED = re.compile(
    r"(?:the )?(?:abstract|introduction|(?:(?:model|notation) and (?:the )?)?main (?:results?|theorems?)"
    r"|conclusions?|discussion|references|bibliography|proofs?(?: of (?:the )?(?:main )?(?:results?|theorems?)\b.*)?)"
)
_EDITORIAL = re.compile(
    r"^(?:why|what|who|how|can|does|let|we|our|you|i|here|this section|step|stage|section|phase \d+|"
    r"exploring|unlocking|understanding|putting it all together|the big picture)\b"
    r"|\b(?:workflows?|checkpoints?|roadmaps?|proof (?:plan|strategy|outline)|proof gaps?|"
    r"peer review|action items?|next steps?|takeaways?|research (?:progress|plan)|project status|to do|todo)\b"
)


def _heading(value, claims):
    # No TeX control sequences, special characters, hidden line breaks or markup.
    must(
        isinstance(value, str)
        and value.isprintable()
        and all(ch in " 0123456789-/(),'’" or unicodedata.name(ch, "").startswith("LATIN ") for ch in value),
        "引理节标题须为单行英文纯文本，不能含 TeX、句末标点或其他标记。",
        422,
    )
    title = " ".join(value.split())
    must(
        0 < len(title) <= 110
        and len(title.split()) <= 16
        and title[0].isalpha()
        and re.fullmatch(r"(?:[^()]|\([^()]+\))+", title)
        and (title[-1].isalnum() or title.endswith(")")),
        "请用简短的英文名词短语作节标题，不超过 16 词、110 个字符，省略编号。",
        422,
    )
    phrase = " ".join(re.findall(r"\w+", title.casefold()))
    must(
        not _RESERVED.fullmatch(phrase) and not _EDITORIAL.search(phrase),
        f"请用本节研究的数学对象或性质作标题，不要重复固定章节或描述写作流程（{title}）。",
        422,
    )
    # A word such as 'Convergence' can also be a claim ID. Look for visible
    # machine IDs, without rejecting a title merely because a noun coincides.
    for token in re.findall(r"[A-Za-z0-9-]+", title):
        internal = token == title or re.search(r"[a-z][A-Z]|\d", token)
        must(token not in claims or not internal, f"节标题含内部命题编号 {token}，请改用数学术语。", 422)
    return title, phrase


REFERENCE_MISMATCH = "稿件实际命题引用与证明依赖图不一致。"


def claim_references(claims):
    """A manuscript may point back along a reviewed proof chain without changing its edges."""
    result = {}
    for key, claim in claims.items():
        direct = set(claim["depends_on"])
        indirect = graph.ancestors(claims, direct) - direct
        result[key] = dict(required=sorted(direct), optional=sorted(indirect))
    return result


def reference_feedback(items, targets):
    issues = []
    for item in items:
        key = item["id"]
        refs = targets[key]
        text = item["statement"] + "\n" + item["proof"]
        used = {label[3:] for label in keys(REF, text) if label.startswith("cl:")}
        required = set(refs["required"])
        missing = required - used
        extra = used - required - set(refs["optional"])
        if missing:
            issues.append(f"{key} 缺少直接依赖 " + "、".join(sorted(missing)))
        if extra:
            issues.append(f"{key} 引用了依赖链以外的命题 " + "、".join(sorted(extra)))
    return REFERENCE_MISMATCH + "。".join(issues) + "。" if issues else ""


def plan(claims, target, sections):
    """Keep the author's grouping and order if it is a proof order of the DAG."""
    must(target in claims and isinstance(sections, list), "稿件的主命题或分节列表无效。", 422)
    result, titles, seen = [], set(), set()

    def check_dependencies(key):
        for dep in claims[key]["depends_on"]:
            must(dep in seen, f"请先证明 {dep} 再证明 {key}，并检查依赖是否缺失或循环。", 422)

    for section in sections:
        must(
            isinstance(section, dict)
            and isinstance(section.get("lead"), str)
            and isinstance(section.get("lemmas"), list)
            and section["lemmas"],
            "每个引理节必须包含引理列表和引导文字，文字可留空。",
            422,
        )
        title, phrase = _heading(section.get("title"), claims)
        must(phrase not in titles, f"节标题重复（{title}），请合并或按数学内容重新命名。", 422)
        titles.add(phrase)
        for key in section["lemmas"]:
            must(
                isinstance(key, str) and key in claims and key != target and key not in seen,
                f"分节只能包含已核查的引理，每条恰好一次。请检查命题 {key}。",
                422,
            )
            check_dependencies(key)
            seen.add(key)
        result.append(dict(title=title, lemmas=list(section["lemmas"]), lead=section["lead"]))
    missing = claims.keys() - seen - {target}
    must(not missing, "以下引理缺少所属章节：" + ", ".join(sorted(missing)), 422)
    check_dependencies(target)
    return result


_THEOREM = re.compile(r"\\begin\s*\{theorem\}.*?\\end\s*\{theorem\}", re.S)


def no_forward_conditions(tex):
    """A theorem statement must be readable without consulting later proofs."""
    source = masked(tex)
    positions = {m[1].strip(): m.start() for m in LABEL.finditer(source)}
    for statement in _THEOREM.finditer(source):
        for ref in REF.finditer(source, statement.start(), statement.end()):
            for label in ref[1].split(","):
                key = label.strip()
                # Label prefixes are chosen by the writer, not a reliable
                # indication of type. Keep forward navigation in the prose.
                must(
                    key in positions and positions[key] < ref.start(),
                    f"主定理前引或缺失 {key}。请在引用前写明条件或定义，引理依赖留到证明中引用。",
                    422,
                )
