"""Bounded, on-demand text extraction for an explicitly chosen local reference."""
from pathlib import Path
import os
import shutil
import signal
import subprocess
import sys
import tempfile

from workspace import Problem

MAX_PDF_BYTES = 32 * 1024 * 1024
MAX_TEXT_BYTES = 1 * 1024 * 1024
TIMEOUT = 18


def extract_reference(raw: bytes) -> str:
    """Return UTF-8 text labelled with physical PDF page numbers."""
    return "\n\n".join(f"[PDF 第 {n} 页]\n{part}" for n, part in extract_pages(raw).items())


def extract_pages(raw: bytes) -> dict:
    """Keep page identity separate from labels that appear inside an article."""
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_PDF_BYTES:
        raise Problem(422, "参考 PDF 为空或超过 32 MiB。请选择相关页的副本。")
    if b"%PDF-" not in raw[:1024]:
        raise Problem(422, "此文件缺少 PDF 标头，请重新选择文献。")
    program = shutil.which("pdftotext")
    if program is None:
        raise Problem(422, "本机缺少 pdftotext。请安装 Poppler 或提供可读取的参考文本。")
    with tempfile.TemporaryDirectory(prefix="polya-reference-") as tmp:
        source = Path(tmp) / "reference.pdf"
        output = Path(tmp) / "reference.txt"
        source.write_bytes(raw)
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--extract", program],
            cwd=tmp, env={"HOME": tmp, "TMPDIR": tmp, "PATH": os.defpath, "LC_ALL": "C"},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        try:
            status = proc.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise Problem(422, "提取参考 PDF 超时，请选择较短的页段。")
        if output.exists() and output.stat().st_size >= MAX_TEXT_BYTES:
            raise Problem(422, "文献文本超过 1 MiB，请只选所需页段后重新审查。")
        if status != 0 or not output.is_file():
            raise Problem(422, "无法提取参考 PDF；请检查文档是否损坏、加密或受读取限制。")
        text = output.read_text(encoding="utf-8")
    pages = {n: part.strip() for n, part in enumerate(text.split("\f"), 1) if part.strip()}
    if not pages:
        raise Problem(422, "此 PDF 没有可抽取的文本层，请提供可检索的版本或摘录。")
    return pages


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--extract":
    # Set limits in an isolated child rather than preexec_fn on the web server's
    # threaded request path. The output file limit is enforced by the kernel.
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_TEXT_BYTES, MAX_TEXT_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (10, 12))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (768 << 20, 768 << 20))
    os.execv(sys.argv[2], [sys.argv[2], "-enc", "UTF-8", "-eol", "unix", "reference.pdf", "reference.txt"])
