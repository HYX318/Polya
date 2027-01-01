"""HTTP request bounds, same-origin checks and response headers."""

import json
import mimetypes
import re
import secrets
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from polya.api.resources import Resource
from polya.core.errors import Problem

MAX_BODY = 32 << 20


class Handler(BaseHTTPRequestHandler):
    server_version = "Polya/1"

    def handle_request(self):
        app = self.server.app
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        try:
            if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                raise Problem(403, "请从启动时显示的本机地址打开。")
            origin = self.headers.get("Origin")
            if (origin and origin != "http://" + host) or self.headers.get("Sec-Fetch-Site") == "cross-site":
                raise Problem(403, "来源不匹配，请回到本地编辑器。")
            path = urlsplit(self.path).path
            session = path in ("/api/session", "/api/research/session")
            if unquote(path).lstrip("/").startswith("api/") and not session:
                cookies = self.headers.get("Cookie", "").split(";")
                if not any(secrets.compare_digest(c.strip(), "polya=" + app.token) for c in cookies):
                    raise Problem(403, "本地会话已失效，请刷新页面。")
            payload = {}
            if self.command != "GET":
                if not secrets.compare_digest(self.headers.get("X-Polya-Token", ""), app.token):
                    raise Problem(403, "缺少有效的本机会话令牌，请刷新页面。")
                length = int(self.headers.get("Content-Length", "0"))
                limit = MAX_BODY
                if self.command == "POST" and path == "/api/research/create":
                    limit = 90 << 20  # 64 MiB of base64-encoded references plus the brief
                elif re.fullmatch(r"/api/research/(parse|[a-f0-9]{24}/sources)", path):
                    limit = 45 << 20
                if not 0 <= length <= limit:
                    raise Problem(413, "请求过大，请缩小选区。")
                if length:
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise Problem(422, "请求需要 JSON 对象。")
            result = app.dispatch(self.command, self.path, payload)
            if isinstance(result, Path):
                self.send_payload(
                    200, result.read_bytes(), mimetypes.guess_type(result.name)[0] or "application/octet-stream"
                )
            elif isinstance(result, Resource):
                self.send_payload(200, result.content, result.mime, filename=result.filename)
            else:
                self.send_json(200, result, session=session)
        except Problem as exc:
            self.send_json(exc.status, {"code": HTTPStatus(exc.status).name, "error": str(exc), "message": str(exc)})
        except (KeyError, ValueError, TypeError) as exc:
            self.send_json(422, {"code": "INVALID_INPUT", "error": f"输入无效，请重新选择文件或范围。{exc}"})
        except (FileNotFoundError, PermissionError, UnicodeError):
            self.send_json(409, {"code": "FILE_CHANGED", "error": "文件不可读或已移动，请刷新工作空间。"})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            print("Pólya request failed:", type(exc).__name__, file=sys.stderr)
            self.send_json(500, {"code": "LOCAL_ERROR", "error": "本地操作失败，请核对文件权限并刷新。"})

    do_GET = do_POST = do_DELETE = do_PATCH = do_PUT = handle_request

    def send_json(self, status, value, session=False):
        self.send_payload(
            status, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8", session
        )

    def send_payload(self, status, content, mime, session=False, filename=""):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        if filename and re.fullmatch("[A-Za-z0-9_.-]+", filename):
            self.send_header("Content-Disposition", 'attachment; filename="' + filename + '"')
        elif filename:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename, safe=""))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-src 'self' blob:; object-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'",
        )
        if session:
            self.send_header("Set-Cookie", f"polya={self.server.app.token}; Path=/api/; HttpOnly; SameSite=Strict")
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *args):
        pass
