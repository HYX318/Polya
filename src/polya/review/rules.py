"""Read shared and manuscript-specific writing rules."""

import re

from polya.core.paths import RESOURCES


def writing_style(claims):
    style = (RESOURCES / "STYLE.md").read_text(encoding="utf8")
    local = (RESOURCES / "PAPER.md").read_text(encoding="utf8")
    anchors = re.search(r"<!-- anchors: (.*?) -->", local)
    if anchors and anchors[1].split() and set(anchors[1].split()) <= claims.keys():
        style += "\n" + local
    return style


def instructions(claims):
    workflow = (RESOURCES / "WORKFLOW.md").read_text(encoding="utf8")
    parts = re.split(r"^## (\w+)\s*$", workflow, flags=re.M)
    roles = dict(zip(parts[1::2], parts[2::2]))
    return writing_style(claims), roles
