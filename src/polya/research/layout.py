"""Final-page checks on locally generated PDFs. No page is sent to an API."""

import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from polya.core.errors import Problem, must
from polya.core.storage import digest


def check_pages(pdf, save):
    programs = {key: shutil.which(key) for key in ("pdftotext", "pdftoppm")}
    must(all(programs.values()), "最终检查需要 Poppler（pdftotext、pdftoppm）。安装后 resume。", 503)
    with TemporaryDirectory(prefix="polya-pages-") as directory:
        path = Path(directory) / "main.pdf"
        path.write_bytes(pdf)

        def run(program, *args):
            try:
                proc = subprocess.run(
                    [programs[program], *args],
                    cwd=directory,
                    timeout=30,
                    env=dict(PATH=os.defpath, HOME=directory, LC_ALL="C", TMPDIR=directory),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    check=True,
                )
                return proc.stdout
            except (OSError, subprocess.SubprocessError):
                raise Problem(503, "Poppler 检查失败，未交付 PDF。请检查本机工具。") from None

        try:
            doc = ElementTree.fromstring(run("pdftotext", "-bbox", "main.pdf", "-"))
        except ElementTree.ParseError:
            # A missing glyph map or malformed XML cannot be repaired by
            # rewriting a proof. Keep the exact candidate for a local retry.
            raise Problem(503, "无法解析 PDF 文字坐标。请检查 Poppler 和数学字体的 Unicode 映射后恢复。") from None

        def coordinate(node, key):
            try:
                value = float(node.get(key))
                if not math.isfinite(value):
                    raise ValueError
                return value
            except (TypeError, ValueError):
                raise Problem(503, "Poppler 返回的页面或文字坐标不完整，未交付 PDF。请检查本机工具。") from None

        pages = doc.findall(".//{*}page")
        must(pages, "Poppler 未返回可核查的页面。请检查本机工具后恢复。", 503)
        checks = []
        for n, page in enumerate(pages, 1):
            words = page.findall("{*}word")
            width, height = coordinate(page, "width"), coordinate(page, "height")
            must(len(words) > 1, f"PDF 第 {n} 页没有正文。", 422)
            for word in words:
                must(
                    0 <= coordinate(word, "xMin") <= coordinate(word, "xMax") <= width
                    and 0 <= coordinate(word, "yMin") <= coordinate(word, "yMax") <= height,
                    f"PDF 第 {n} 页有文字超出页面。",
                    422,
                )
                must(
                    not re.search(r"\?\?|\[\?\]|\\(?:begin|end|eqref|ref|cite)\{", word.text or ""),
                    f"PDF 第 {n} 页出现未解析引用或 TeX 片段。",
                    422,
                )
            png = run("pdftoppm", "-png", "-scale-to", "1350", "-singlefile", "-f", str(n), "-l", str(n), "main.pdf")
            must(png.startswith(b"\x89PNG\r\n\x1a\n"), f"PDF 第 {n} 页无法渲染。", 503)
            name = save(n, png)
            checks.append(dict(page=n, width=width, height=height, words=len(words), preview=name, sha256=digest(png)))
        return checks
