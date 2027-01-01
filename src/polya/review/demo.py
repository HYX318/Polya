"""Deterministic editor demo using the bundled example manuscripts."""

from polya.core.errors import Cancelled


def demo_call(role, packet, cancelled):
    if cancelled.wait(0.08):
        raise Cancelled()
    if role == "polish":
        from polya.review.polishing import demo_edits

        return demo_edits(packet), None
    targets = packet["targets"]
    result = {"summary": "离线演示只运行固定样例规则，数学结论须独立核查。", "issues": []}
    order_example = next(
        (t for t in targets if r"$u_-(R)\le u_+(-R)$" in t["text"] and r"$a_n+R\le b_n-R$" in t["text"]), None
    )
    if role == "architect":
        result["dependencies"] = []
        if order_example:
            result["summary"] = (
                "此示例先固定 R，利用单调性比较两个平移位置，再依次取 n 和 R 的极限。这一步给出内端点序关系的方向。"
            )
            if any(c["id"] == "rem:limits" for c in packet["context"].get("outline", {}).get("claims", [])):
                result["dependencies"].append(
                    dict(
                        target_id=order_example["id"],
                        claim_id="rem:limits",
                        kind="premise",
                        reason="最后取两端极限用到有界单调函数的单侧极限存在。",
                    )
                )
    if role == "referee" and order_example:
        result["summary"] = "示例中先在固定位置取极限，然后才让 R 趋于无穷；应保留这一顺序及非严格不等号。"
    if role == "literature":
        result.update(sources=[], summary="离线演示没有检索外部原文，来源适用性待核。")
    if role in ("editor", "writing"):
        before = "It is clear that the sequence is bounded."
        result["candidates"] = [
            dict(
                target_id=t["id"],
                before=before,
                after="The sequence is bounded.",
                reason="删去句首评价，保留有界性断言。",
                impact="不改变数学内容。",
                strength="preserved",
                group="none",
                issue_ids=[],
                evidence_ids=[],
            )
            for t in targets
            if t["text"].count(before) == 1
        ]
        result["summary"] = (
            "示例证明中可删去句首评价，保留其余推导。" if result["candidates"] else "当前选区未命中离线示例的固定句型。"
        )
    if role == "editor" and order_example:
        result["summary"] += (
            " 固定 R 的比较给出下游命题所用的非严格序，应保留。本次演示没有外部原文，能否直接引用仍待核实。"
        )
    if role == "verifier":
        if packet.get("mode") == "language_flow":
            result["summary"] = "已按示例规则比较原句和候选句的含义。"
        result.update(
            decision="clear",
            resolutions=[
                dict(id=i["id"], verdict="resolved", reason="离线演示的固定裁决。") for i in packet["objections"]
            ],
            patches=[dict(id=p["id"], verdict="verified", reason="前后均断言序列有界。") for p in packet["candidates"]],
        )
    return result, None
