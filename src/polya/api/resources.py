"""Static files and binary responses shared by the local HTTP endpoints."""

import mimetypes
import re
from dataclasses import dataclass

from polya.core.errors import Problem
from polya.core.paths import STATIC
from polya.core.storage import load_json


@dataclass(frozen=True)
class Resource:
    content: bytes
    mime: str
    filename: str = ""


def static_asset(parts):
    name = "/".join(parts) or "index.html"
    asset = (STATIC / name).resolve()
    if (
        not asset.is_relative_to(STATIC)
        or not asset.is_file()
        or asset.suffix not in (".html", ".js", ".css", ".woff2", ".svg", ".png", ".ico")
    ):
        raise Problem(404, "资源不存在。")
    return asset


def raw_file(ws, fid):
    path = ws.path(fid)
    if path.suffix.lower() not in (".pdf", ".jpg", ".jpeg", ".png", ".eps"):
        raise Problem(422, "请选择 PDF 或图像资源。")
    return Resource(ws.bytes(fid), mimetypes.guess_type(path.name)[0] or "application/octet-stream")


def build_output(directory, branch):
    bid = branch[1]
    if not re.fullmatch("[0-9a-f]{32}", bid):
        raise Problem(404, "编译记录不存在。")
    matches = list(directory.glob("*/" + bid + "/build.json"))
    if len(matches) == 1:
        if len(branch) == 2:
            return load_json(matches[0])
        pdf = matches[0].with_name("output.pdf")
        if branch[2] == "pdf" and pdf.is_file():
            return pdf
    raise Problem(404, "编译产物不存在。")
