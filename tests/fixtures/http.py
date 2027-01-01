"""Drive the real HTTP handler without binding a port."""

import json
from io import BytesIO
from types import SimpleNamespace

from polya.api.server import Handler


class InMemoryConnection:
    """Only the TCP transport is replaced. Router, auth, workers and disk are real."""

    def __init__(self, request):
        self.input = BytesIO(request)
        self.output = BytesIO()

    def makefile(self, *args):
        return self.input

    def sendall(self, block):
        self.output.write(block)


class HTTPClient:
    def call(self, method, path, body=None, status=200, auth=True, headers=()):
        data = json.dumps(body).encode() if body is not None else b""
        lines = [
            f"{method} {path} HTTP/1.1",
            "Host: localhost:8765",
            "Connection: close",
            f"Content-Length: {len(data)}",
            *headers,
        ]
        if auth:
            lines += ["Cookie: polya=" + self.app.token, "X-Polya-Token: " + self.app.token]
        conn = InMemoryConnection(("\r\n".join(lines) + "\r\n\r\n").encode() + data)
        Handler(conn, ("127.0.0.1", 43210), SimpleNamespace(app=self.app, server_address=("127.0.0.1", 8765)))
        head, raw = conn.output.getvalue().split(b"\r\n\r\n", 1)
        self.assertEqual(int(head.split()[1]), status, raw[:1800])
        return json.loads(raw) if b"application/json" in head else raw
