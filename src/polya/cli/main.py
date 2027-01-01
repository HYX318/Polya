"""Pólya 本地科研工作台与数学论文编辑器。"""

import argparse
import errno
import os
import sys
import threading
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path

from polya.api.application import Application
from polya.api.server import Handler
from polya.cli.instance import HOST, acquire, announce
from polya.providers.config import configured_provider, load_project_env
from polya.research.store import version

DEFAULT_PORT = 8765


def data_root():
    if os.getenv("POLYA_DATA"):
        return Path(os.environ["POLYA_DATA"]).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Pólya"
    return Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share")) / "polya"


def open_browser(url):
    try:
        if webbrowser.open_new_tab(url):
            return
    except (OSError, webbrowser.Error):
        pass
    print(f"请在浏览器中打开 {url}", file=sys.stderr, flush=True)


def bind_server(port):
    """Try a stable fallback before asking the OS. The successful bind reserves the port."""
    candidates = (DEFAULT_PORT, DEFAULT_PORT + 1) if port is None else (port,)
    for candidate in candidates:
        try:
            return ThreadingHTTPServer((HOST, candidate), Handler)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE or candidate == 0:
                raise
            if port is not None:
                raise OSError(f"端口 {port} 已被占用。请省略 --port 参数，或用 --port 0 自动分配空闲端口。") from exc
    return ThreadingHTTPServer((HOST, 0), Handler)


def page_url(port, research):
    return f"http://{HOST}:{port}" + ("/research.html" if research else "")


def reuse(args, owner):
    port = owner["port"]
    url = page_url(port, args.research)
    running = f"Pólya 已在运行（进程 {owner['pid']}）  {url}"
    if owner["engine"] != version():
        raise OSError(f"{running}\n本机代码已更新。请在任务暂停后，在原终端按 Ctrl-C，再重新运行启动命令。")
    if args.port not in (None, 0, port):
        raise OSError(f"{running}\n同一数据目录不能再监听端口 {args.port}。请省略 --port 参数以使用已有服务。")
    print(running, flush=True)
    if not args.no_browser:
        open_browser(url)


def serve(args):
    args.data.mkdir(mode=0o700, exist_ok=True, parents=True)
    info = args.data / "server-info.json"
    with (args.data / "server.lock").open("a") as lock:
        owner = acquire(lock, info)
        if owner:
            return reuse(args, owner)
        with bind_server(args.port) as server:
            server.app = Application(args.data)
            if args.port is None and server.server_port != DEFAULT_PORT:
                print(f"默认端口 {DEFAULT_PORT} 已被占用，已改用 {server.server_port}。", file=sys.stderr)
            url = page_url(server.server_port, args.research)
            with announce(info, server):
                print(f"Pólya   {url}   Ctrl-C 退出", flush=True)
                if not args.no_browser:
                    threading.Thread(target=open_browser, args=(url,), daemon=True).start()
                server.serve_forever()


def main():
    if sys.argv[1:2] == ["research"]:
        from polya.cli.research import main as research_main

        return research_main(sys.argv[2:])
    p = argparse.ArgumentParser(description=__doc__)
    p.epilog = "自主科研命令请运行 python3 polya.py research --help"
    p.add_argument(
        "--port", type=int, help=f"指定监听端口，0 由系统分配。省略时优先使用 {DEFAULT_PORT}，占用时自动换端口"
    )
    p.add_argument("--data", type=Path, default=data_root())
    p.add_argument("--no-browser", action="store_true", help="打印本机地址，不自动打开浏览器。已有服务时直接返回")
    p.add_argument("--research", action="store_true", help="直接打开科研工作台，不自动选择目录或启动研究")
    args = p.parse_args()
    if args.port is not None and not 0 <= args.port <= 65535:
        p.error("--port 必须是 0 到 65535 之间的整数")
    try:
        load_project_env()
        if not args.research:
            configured_provider()
    except (OSError, ValueError) as exc:
        p.exit(1, f"模型配置无效。{exc}\n")
    os.umask(0o077)
    try:
        serve(args)
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        p.exit(1, f"本地服务无法启动：{exc}\n")


if __name__ == "__main__":
    sys.exit(main())
