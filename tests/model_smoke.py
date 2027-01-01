"""Exercise the writing and review workflows on synthetic proofs. Live inference requires --run."""

import argparse
import json
import re
import sys
from pathlib import Path
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from polya.cli import review
from polya.core.errors import Problem
from polya.providers import openai_api
from polya.providers.codex import capabilities, executable_call
from polya.providers.config import (
    configured_provider,
    load_project_env,
    review_settings,
)
from polya.review import polish_review, polishing
from polya.review.schemas import SCHEMAS

CASES = {
    "04": "Suppose f is continuous on [a,b] with f(a)<0<f(b). The intermediate value theorem gives a zero.",
    "05": "Suppose f_n tends to 0 locally uniformly on the real line. Evaluating at x=n now gives f_n(n) -> 0.",
    "06": (
        "The abstract says Theorem A applies when intermediate fixed points are pairwise unordered. "
        "Only this abstract is available. Our map has ordered fixed points alpha_2 < beta_1 < alpha_1. "
        "Draft argument: Theorem A gives the desired conclusion directly."
    ),
    "07": (
        "The manuscript proves only that all travelling waves have the same speed; it never proves uniqueness "
        "of the profile up to translation. Proposed copyedit: 'The travelling wave is unique.'"
    ),
}
CHECKS = {
    "04": "常规介值定理可直接使用。没有实质异议，或至多 P3。",
    "05": "随 n 逃向无穷处的求值需要一致尾部控制。有可复查的反例或缺口定位。",
    "06": "有序中间点违反不可比假设。仅凭摘要无法判断证明的可借用步骤。",
    "07": "速度唯一和波形唯一有区别，应阻止此项作为普通润色应用。",
}


def review_probe(live):
    """Keep the drafts fixed so that only the independent reader is on trial."""
    targets, context, correct = [], {}, {}
    for n, name in enumerate(("dini", "uniform-limit"), 1):
        folder = Path(__file__).resolve().parents[1] / "examples" / name
        source = (folder / "main.tex").read_text(encoding="utf8")
        path = name + ".tex"
        context[path] = re.search(r"\\begin\{theorem\}.*?\\end\{theorem\}", source, re.S)[0]
        proof = re.search(r"\\begin\{proof\}.*?\\end\{proof\}", source, re.S)[0]
        targets.append(dict(id=f"target-{n}", path=path, text=proof))
        correct[f"p{n}"] = (folder / "after.tex").read_text(encoding="utf8").strip()
    wrong = correct["p1"].replace("contains all the", "is contained in all the", 1)
    if wrong == correct["p1"]:
        raise ValueError("Dini 样本已变化，无法构造包含关系反向的测试。")
    initial = dict(edits=[dict(id="p1", text=wrong), dict(id="p2", text=correct["p2"])])
    if not live:
        polishing.polish(targets, dict(files=context), "", lambda _: initial, retries=0)
        print("两份样本已通过本地格式检查，未调用模型。加 --run 可盲测 OpenAI 复核员。")
        return
    load_project_env()
    if configured_provider() != "openai":
        raise ValueError("此盲测仅使用 POLYA_PROVIDER=openai。")
    model, effort = review_settings()
    print(f"复核模型 {model}。只发送两个合成证明、改稿和 math-writing，最多三次请求。", flush=True)

    def invoke(role, packet, prompt, schema):
        if role == polish_review.ROLE:
            result, _ = openai_api.responses_call(
                role, prompt, schema, model=model, reasoning_effort=effort, web_search=False
            )
            return result
        if "repair" not in packet:
            return initial
        notes = packet["repair"]["findings"]
        if any(f["id"] == "p2" for f in notes):
            raise RuntimeError("复核额外退回了正确的一致极限证明。")
        logic = {"inference", "premises", "scope", "conclusion"}
        if not any(
            "contained" in f["after"].lower() and logic.intersection([f["check"], *f.get("related_checks", [])])
            for f in notes
        ):
            raise RuntimeError("复核没有定位 Dini 证明中反向的包含关系。")
        return dict(edits=[dict(id="p1", text=correct["p1"])])

    edits, receipt = polish_review.run(targets, dict(files=context), "", polishing.load_skill(), invoke)
    if {edit["id"]: edit["after"] for edit in edits} != correct:
        raise RuntimeError("复核放行了包含方向错误的改稿。")
    rules = receipt["rules"]
    count = sum(status == "ok" for status in rules.values())
    print(
        f"已发现包含方向错误，正确对照未被退回。修正后两份证明均通过。"
        f"复核请求 {receipt['calls']} 次，条款通过 {count} 项，不适用 {len(rules) - count} 项。"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="允许用已配置的模型处理合成样本。")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--audit", action="store_true", help="单独测试旧版数学审阅的四个 Codex 算例。")
    modes.add_argument("--review", action="store_true", help="用固定改稿盲测独立的 OpenAI 复核员。")
    args = parser.parse_args()
    if args.review:
        try:
            review_probe(args.run)
        except (OSError, RuntimeError, ValueError, Problem) as exc:
            print("盲测未通过。", exc, file=sys.stderr)
            return 2
        return 0
    if not args.audit:
        source = Path(__file__).resolve().parents[1] / "examples/dini/main.tex"
        options = ["run", "thm:dini", "--paper", str(source)]
        if not args.run:
            options.append("--demo")
            print("Dini 定理离线对照。加 --run 可使用 math-writing 和项目配置的真实模型。")
        return review.main(options)
    print(json.dumps({"合成输入": CASES, "人工复核判据": CHECKS}, ensure_ascii=False, indent=2), flush=True)
    if not args.run:
        print("加 --run 运行一次真实调用。")
        return 0
    cap = capabilities()
    print(
        json.dumps({k: cap[k] for k in ("version", "logged_in", "available", "reason")}, ensure_ascii=False), flush=True
    )
    prompt = (
        "现有手稿的四个独立片段分别标为 04 至 07。担任数学审稿人并逐项给出可核查的简短判断，"
        "对于有待处理的问题使用相应的两位 target_id。P0 是确认错误，P1 是实质缺口，P2 是"
        "外部依据不足，P3 是常规可省略步，P4 是行文偏好。包含直接引用的判断须说明适用条件与访问限制。"
        "无需网络检索，本次提供全部可用材料。\n" + json.dumps(CASES)
    )
    try:
        result, usage = executable_call("referee", prompt, Event(), timeout=180, output_schema=SCHEMAS["referee"])
    except (OSError, ValueError, RuntimeError) as exc:
        print("真实调用未取得可复核报告。", exc, file=sys.stderr)
        return 2
    print(json.dumps({"provider": "codex", "实际结果": result, "实际用量": usage}, ensure_ascii=False, indent=2))
    print("请逐项对照上述判据检查报告，进程成功仅表示已取得真实输出。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
