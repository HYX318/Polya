"""Final-page checks on locally generated PDFs. No page is sent to an API."""
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from workspace import Problem, must
from .store import digest


def check_pages(pdf, save):
    programs = {key: shutil.which(key) for key in ("pdftotext", "pdftoppm")}
    must(all(programs.values()), "最终检查需要 Poppler（pdftotext、pdftoppm）。安装后 resume。", 503)
    with TemporaryDirectory(prefix="polya-pages-") as directory:
        path = Path(directory) / "main.pdf"
        path.write_bytes(pdf)

        def run(program, *args):
            try:
                proc = subprocess.run([programs[program], *args], cwd=directory, timeout=30,
                                      env=dict(PATH=os.defpath, HOME=directory, LC_ALL="C", TMPDIR=directory),
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      check=True)
                return proc.stdout
            except (OSError, subprocess.SubprocessError):
                raise Problem(503, "Poppler 检查失败，未交付 PDF。请检查本机工具。") from None

        try:
            doc = ElementTree.fromstring(run("pdftotext", "-bbox", "main.pdf", "-"))
        except ElementTree.ParseError:
            raise Problem(422, "PDF 没有可解析的文字坐标。") from None
        pages = doc.findall(".//{*}page")
        must(pages, "PDF 没有可核查的页面。", 422)
        checks = []
        for n, page in enumerate(pages, 1):
            words = page.findall("{*}word")
            width, height = float(page.get("width")), float(page.get("height"))
            must(len(words) > 1, f"PDF 第 {n} 页没有正文。", 422)
            for word in words:
                must(0 <= float(word.get("xMin")) <= float(word.get("xMax")) <= width and
                     0 <= float(word.get("yMin")) <= float(word.get("yMax")) <= height,
                     f"PDF 第 {n} 页有文字超出页面。", 422)
                must(not re.search(r"\?\?|\[\?\]|\\(?:begin|end|eqref|ref|cite)\{", word.text or ""),
                     f"PDF 第 {n} 页出现未解析引用或 TeX 片段。", 422)
            png = run("pdftoppm", "-png", "-scale-to", "1350", "-singlefile", "-f", str(n), "-l", str(n),
                      "main.pdf")
            must(png.startswith(b"\x89PNG\r\n\x1a\n"), f"PDF 第 {n} 页无法渲染。", 503)
            name = save(n, png)
            checks.append(dict(page=n, width=width, height=height, words=len(words), preview=name,
                               sha256=digest(png)))
        return checks

