"""OpenAI Responses and read-only Models transport."""

import http.client
import json
import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request

from polya.core.errors import Cancelled
from polya.core.schema import validate
from polya.core.source_urls import document_url


def _api_key():
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key or any(not 33 <= ord(ch) <= 126 for ch in key):
        raise RuntimeError("请在服务环境中设置有效的 OPENAI_API_KEY。")
    return key


def _check_cancelled(cancelled):
    if cancelled is not None and cancelled.is_set():
        raise Cancelled()


def _proxy_for_api():
    proxies = urllib.request.getproxies()
    proxy = proxies.get("https") or proxies.get("all") or proxies.get("socks")
    if not proxy or urllib.request.proxy_bypass("api.openai.com"):
        return None
    # macOS can report a SOCKS proxy with the generic "socks://" scheme.
    if proxy.lower().startswith("socks://"):
        return "socks5h://" + proxy.split("://", 1)[1]
    return proxy


def _response(status, raw, limit):
    if limit and len(raw) > limit:
        raise RuntimeError("OpenAI 模型目录响应过大。")
    # Only our own diagnostics are exposed. Error bodies can contain private input.
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        payload = None
    return status, payload if isinstance(payload, dict) else {}


def _request_via_proxy(key, path, data, cancelled, timeout, proxy, limit):
    curl = shutil.which("curl")
    if not curl:
        raise RuntimeError("已配置代理，但未找到 curl。请安装 curl 并重启 Pólya。")
    env = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR", "CURL_CA_BUNDLE")
        if k in os.environ
    }
    env["https_proxy"] = proxy
    deadline = time.monotonic() + timeout
    # Keep the bearer out of process arguments and the environment; send the manuscript on stdin.
    with tempfile.TemporaryFile() as headers:
        headers.write(("Authorization: Bearer " + key + "\n").encode("ascii"))
        headers.seek(0)
        cmd = [
            curl,
            "--disable",
            "--silent",
            "--proto",
            "=https",
            "--globoff",
            "--connect-timeout",
            str(min(15, timeout)),
            "--max-time",
            str(timeout),
            "--header",
            "@/dev/fd/" + str(headers.fileno()),
        ]
        if data is not None:
            cmd.extend(["--header", "Content-Type: application/json", "--data-binary", "@-"])
        if limit:
            cmd.extend(["--max-filesize", str(limit)])
        cmd.extend(["--write-out", "\\n%{http_code}", "https://api.openai.com" + path])
        with subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            pass_fds=(headers.fileno(),),
        ) as proc:
            try:
                while True:
                    _check_cancelled(cancelled)
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeError("通过代理调用 OpenAI API 超时。")
                    try:
                        output, _ = proc.communicate(
                            data, timeout=min(0.25, remaining) if cancelled is not None else remaining
                        )
                        break
                    except subprocess.TimeoutExpired:
                        data = None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
    _check_cancelled(cancelled)
    if proc.returncode:
        errors = {
            5: "无法解析代理主机名。",
            6: "DNS 无法解析 api.openai.com。SOCKS5 代理可用 socks5h:// 让代理解析域名。",
            7: "通过代理连接 OpenAI API 失败，请检查代理地址、端口和监听状态。",
            28: "通过代理调用 OpenAI API 超时。",
            35: "通过代理连接 OpenAI API 时 TLS 握手失败。",
            60: "OpenAI API 的 TLS 证书未通过验证，请检查系统证书或 CURL_CA_BUNDLE。",
            63: "OpenAI API 响应过大。",
            77: "无法读取 TLS 根证书文件。",
            97: "SOCKS 代理握手失败，请检查代理协议和认证。",
        }
        raise RuntimeError(errors.get(proc.returncode, f"代理传输中断（curl {proc.returncode}）。"))
    raw, separator, status = output.rpartition(b"\n")
    if not separator or len(status) != 3 or not status.isdigit():
        raise RuntimeError("代理没有返回有效的 HTTP 状态码。")
    return _response(int(status), raw, limit)


def _request(key, path, *, timeout, data=None, cancelled=None, limit=None):
    deadline = time.monotonic() + timeout
    proxy = _proxy_for_api()
    if data is None:
        timeout = deadline - time.monotonic()
        if timeout <= 0:
            raise RuntimeError("读取 OpenAI 模型目录超时。")
    if proxy:
        return _request_via_proxy(key, path, data, cancelled, timeout, proxy, limit)
    conn = http.client.HTTPSConnection("api.openai.com", timeout=min(15, timeout))
    finished = threading.Event()
    try:
        conn.connect()
        _check_cancelled(cancelled)
        if time.monotonic() >= deadline:
            raise TimeoutError()
        sock = conn.sock
        sock.settimeout(max(0.001, deadline - time.monotonic()))

        def interrupt():
            # Interrupt a blocked response read when the author cancels or time expires.
            while not finished.wait(0.2):
                if (cancelled is not None and cancelled.is_set()) or time.monotonic() >= deadline:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return

        threading.Thread(target=interrupt, daemon=True).start()
        headers = {"Authorization": "Bearer " + key}
        if data is not None:
            headers["Content-Type"] = "application/json"
        conn.request("GET" if data is None else "POST", path, body=data, headers=headers)
        with conn.getresponse() as response:
            raw = response.read(limit + 1) if limit else response.read()
            status = response.status
    except (OSError, http.client.HTTPException) as exc:
        _check_cancelled(cancelled)
        if isinstance(exc, (socket.timeout, TimeoutError)) or time.monotonic() >= deadline:
            raise RuntimeError("直连 OpenAI API 超时。如需代理，请在 .env 设置 HTTPS_PROXY。") from None
        if isinstance(exc, socket.gaierror):
            raise RuntimeError("DNS 无法解析 api.openai.com，请检查 DNS 或 HTTPS_PROXY。") from None
        if isinstance(exc, ssl.SSLCertVerificationError):
            raise RuntimeError("OpenAI API 的 TLS 证书未通过验证，请检查系统证书或 SSL_CERT_FILE。") from None
        if isinstance(exc, ssl.SSLError):
            raise RuntimeError("直连 OpenAI API 时 TLS 握手失败。") from None
        raise RuntimeError("直连 OpenAI API 时连接失败或中断。如需代理，请在 .env 设置 HTTPS_PROXY。") from None
    finally:
        finished.set()
        conn.close()
    return _response(status, raw, limit)


def _post(key, body, cancelled, timeout):
    return _request(
        key, "/v1/responses", data=json.dumps(body, ensure_ascii=False).encode(), cancelled=cancelled, timeout=timeout
    )


def list_models(*, timeout=10) -> list[dict]:
    """Read the key's catalogue with a shared deadline. No prompt, tools or inference."""
    key = _api_key()
    deadline = time.monotonic() + timeout
    models, cursors = {}, set()
    path = "/v1/models"
    for _ in range(8):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("读取 OpenAI 模型目录超时。")
        try:
            status, page = _request(key, path, timeout=remaining, limit=4 << 20)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise RuntimeError("读取 OpenAI 模型目录失败，请检查网络和代理。") from None
        if time.monotonic() >= deadline:
            raise RuntimeError("读取 OpenAI 模型目录超时。")
        if status != 200:
            hints = {
                401: "请检查 OPENAI_API_KEY。",
                403: "请检查该项目的模型读取权限。",
                429: "请求过于频繁，请稍后刷新。",
            }
            raise RuntimeError(f"OpenAI 模型目录返回 HTTP {status}。{hints.get(status, '请稍后刷新。')}")
        data, more = page.get("data"), page.get("has_more", False)
        if page.get("object", "list") != "list" or not isinstance(data, list) or type(more) is not bool:
            raise RuntimeError("OpenAI 模型目录格式无效。")
        for item in data:
            model = item.get("id") if isinstance(item, dict) else None
            if not isinstance(model, str) or not model.strip() or not model.isprintable() or key in model:
                raise RuntimeError("OpenAI 模型目录包含无效的模型 ID。")
            models.setdefault(model, item)
        if not more:
            return list(models.values())
        cursor = page.get("last_id")
        if not data or cursor != data[-1]["id"] or len(cursor) > 512 or cursor in cursors:
            raise RuntimeError("OpenAI 模型目录分页异常，请重新刷新。")
        cursors.add(cursor)
        path = "/v1/models?" + urllib.parse.urlencode({"after": cursor})
    raise RuntimeError("OpenAI 模型目录页数过多，未能读取完整列表。")


def _usage(raw):
    if not isinstance(raw, dict):
        return None
    inputs = raw.get("input_tokens_details", {})
    outputs = raw.get("output_tokens_details", {})
    if not isinstance(inputs, dict) or not isinstance(outputs, dict):
        return None
    counts = {key: raw.get(key) for key in ("input_tokens", "output_tokens")}
    if "total_tokens" in raw:
        counts["total_tokens"] = raw["total_tokens"]
    if "cached_tokens" in inputs:
        counts["cached_input_tokens"] = inputs["cached_tokens"]
    if "reasoning_tokens" in outputs:
        counts["reasoning_tokens"] = outputs["reasoning_tokens"]

    # A cache write replaces ordinary input billing. Never guess its lifetime
    # or discard an invalid count, which would release the gateway reservation.
    if "cache_write_tokens_details" in inputs:
        writes = inputs["cache_write_tokens_details"]
        if not isinstance(writes, dict):
            return None
        counts["cache_write_30m_tokens"] = writes.get("ttl_30m_tokens")
        counts["cache_write_12h_tokens"] = writes.get("ttl_12h_tokens")
    if "cache_write_tokens" in inputs:
        counts["cache_write_tokens"] = inputs["cache_write_tokens"]
    if any(type(n) is not int or n < 0 for n in counts.values()):
        return None
    if "cache_write_tokens_details" in inputs or "cache_write_tokens" in inputs:
        written = counts.get("cache_write_30m_tokens", 0) + counts.get("cache_write_12h_tokens", 0)
        if counts.get("cache_write_tokens", written) != written:
            return None
        counts["cache_write_tokens"] = written
    if (
        counts.get("cached_input_tokens", 0) + counts.get("cache_write_tokens", 0) > counts["input_tokens"]
        or counts.get("reasoning_tokens", 0) > counts["output_tokens"]
        or ("total_tokens" in counts and counts["total_tokens"] != counts["input_tokens"] + counts["output_tokens"])
    ):
        return None
    return counts


def _search_evidence(result, output):
    # A search hit or URL citation alone is not evidence the full text was opened.
    queries, opened, searched = [], set(), False
    for item in output:
        if item.get("type") != "web_search_call" or item.get("status") != "completed":
            continue
        action = item.get("action") or {}
        if action.get("type") == "search":
            searched = True
            terms = action.get("queries") or [action.get("query")]
            queries.extend(q.strip() for q in terms if isinstance(q, str) and q.strip())
        elif action.get("type") in ("open_page", "find_in_page"):
            url = action.get("url")
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                opened.add(document_url(url))
    result["queries"] = list(dict.fromkeys(queries))
    if not searched and not opened:
        result.update(search="unavailable", sources=[])
        if "summary" in result:
            result["summary"] = "API 未返回已完成的公开检索记录。"
        return
    if not queries and result.get("search") == "searched":
        result["search"] = "partial"
    for source in result["sources"]:
        if document_url(source["url"]) not in opened:
            if source.get("access") == "full_text":
                source.update(access="unavailable", relation="unverified")
            elif source["relation"] in ("direct", "adapt"):
                source["relation"] = "unverified"


def responses_call(
    role,
    prompt,
    schema,
    cancelled=None,
    *,
    model,
    reasoning_effort=None,
    web_search=False,
    on_usage=None,
    timeout=300,
    max_output_tokens=None,
):
    """Return the validated role result and token counts. Send exactly one request."""
    _check_cancelled(cancelled)
    key = _api_key()
    body = dict(
        model=model,
        input=prompt,
        store=False,
        text={"format": {"type": "json_schema", "name": role, "strict": True, "schema": schema}},
    )
    if max_output_tokens is not None:
        if type(max_output_tokens) is not int or max_output_tokens < 1:
            raise ValueError("max_output_tokens 必须是正整数。")
        body["max_output_tokens"] = max_output_tokens
    if reasoning_effort:
        body["reasoning"] = {"effort": reasoning_effort}
    if web_search:
        body["tools"] = [{"type": "web_search"}]
    status, response = _post(key, body, cancelled, timeout)
    usage = _usage(response.get("usage"))
    if on_usage is not None and usage is not None:
        on_usage(dict(response_id=response.get("id") or "", model=response.get("model") or model, usage=usage))
    _check_cancelled(cancelled)
    if not 200 <= status < 300:
        hints = {
            400: "请检查模型、推理强度以及所选模型对工具和结构化输出的支持。",
            401: "请检查 OPENAI_API_KEY。",
            403: "请检查该项目使用此模型的权限。",
            404: "请检查模型 ID 及其可用权限。",
            429: "请检查 API 可用额度和速率限制。",
        }
        raise RuntimeError(f"OpenAI API 返回 HTTP {status}。{hints.get(status, '请检查服务状态后重试。')}")
    if response.get("status") != "completed":
        raise RuntimeError("OpenAI API 未完成此次回复。")
    output = response.get("output") or []
    messages = [
        i
        for i in output
        if i.get("type") == "message" and i.get("role") == "assistant" and i.get("phase") != "commentary"
    ]
    content = messages[-1].get("content", []) if messages else []
    if any(part.get("type") == "refusal" for part in content):
        raise RuntimeError("OpenAI API 拒绝了此次请求。")
    answer = "".join(part["text"] for part in content if part.get("type") == "output_text")
    try:
        result = json.loads(answer)
    except ValueError:
        if role in ("polish", "polish_review"):
            raise ValueError("返回的润色稿格式有误。" if role == "polish" else "返回的复核结果格式有误。") from None
        raise RuntimeError("OpenAI API 未返回可解析的结构化审查结果。") from None
    validate(result, schema)
    if web_search and "queries" in result and "sources" in result:
        _search_evidence(result, output)
    return result, usage
