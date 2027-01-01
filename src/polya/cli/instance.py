"""Find the owner of the local data lock without trusting a port number alone."""

import json
import os
import time
from contextlib import closing, contextmanager
from http.client import HTTPConnection, HTTPException

from polya.core.storage import digest, store_json

HOST = "127.0.0.1"


@contextmanager
def announce(path, server):
    # Publish separately: replacing the locked file would let another writer in.
    info = dict(pid=os.getpid(), port=server.server_port, engine=server.app.research.engine)
    store_json(path, dict(info, fingerprint=digest([server.app.token, info])))
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def _identify(path):
    """Check the live, read-only session endpoint directly, without proxies or redirects."""
    try:
        with path.open("rb") as f:
            info = json.loads(f.read(2048))
        if not isinstance(info, dict):
            return
        port, pid = info["port"], info["pid"]
        if type(port) is not int or not 0 < port < 65536 or type(pid) is not int or pid <= 0:
            return
        fingerprint = info.pop("fingerprint")
        if not isinstance(info["engine"], str) or not isinstance(fingerprint, str):
            return
        with closing(HTTPConnection(HOST, port, timeout=0.6)) as conn:
            conn.request("GET", "/api/research/session")
            response = conn.getresponse()
            if response.status != 200:
                return
            token = json.loads(response.read(2048))["token"]
        if isinstance(token, str) and token and digest([token, info]) == fingerprint:
            return info
    except (OSError, HTTPException, KeyError, TypeError, ValueError, RecursionError):
        return


def acquire(lock, path):
    """Take the exclusive lock or identify the server that already holds it."""
    import fcntl

    deadline = time.monotonic() + 1.5
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return None
        except BlockingIOError:
            owner = _identify(path)
            if owner:
                return owner
            # A simultaneous launch may still be constructing the application.
            if time.monotonic() >= deadline:
                raise OSError(
                    "此数据目录已有运行中的 Pólya 进程，暂时无法确认服务地址。"
                    "请查看原终端，若是旧版服务，请在任务暂停后按 Ctrl-C 再启动。"
                ) from None
            time.sleep(0.05)
