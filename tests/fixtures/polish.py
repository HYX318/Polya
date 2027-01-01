"""Synthetic writing rules and deterministic model responses."""

SKILL = """--- math-writing/SKILL.md ---
---
name: math-writing
---
# Personal style

Follow the statement-led style of the paper.
Keep all indispensable derivations.

- Prefer concise prose.
- State which hypothesis is used.
  Explain the purpose of a choice locally.

## Revision workflow

- Make only the requested local edit.
- Compile after each mathematical or typographical patch.
--- math-writing/references/fang-zhao-paper-style.md ---
## Final checklist

- Does every limit specify its topology?
- Does the final PDF show correct formula rendering?
--- math-writing/references/language-expression-corpus.md ---
## Concision

Prefer a concrete subject.

Useful frames:

- \x60A sample sentence.\x60"""


def accepted_review(packet, schema):
    """Construct only the required test fields, with no proposed new text."""
    fields = schema["properties"]["passages"]["items"]["required"]
    rules = schema["properties"]["rules"]["properties"]
    rows = [
        {field: item["id"] if field == "id" else "ok" for field in fields}
        for item in packet["passages"]
        if "after" in item
    ]
    return dict(passages=rows, rules={code: spec["enum"][0] for code, spec in rules.items()}, findings=[])


def rejection(packet, schema, before, after, check="inference", pid="p1"):
    reply = accepted_review(packet, schema)
    if check in reply["rules"]:
        reply["rules"][check] = "revise"
    else:
        next(r for r in reply["passages"] if r["id"] == pid)[check] = "revise"
    reply["findings"].append(
        dict(id=pid, check=check, before=before, after=after, problem="The connective reverses the implication.")
    )
    return reply
