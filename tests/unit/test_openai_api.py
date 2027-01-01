import json
import os
import socket
import subprocess
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

from polya.core.errors import Cancelled
from polya.providers.openai_api import list_models, responses_call
from polya.review.schemas import SCHEMAS


class ResponsesTransport(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"OPENAI_API_KEY": "test-token"})
        env.start()
        self.addCleanup(env.stop)
        discovery = patch("urllib.request.getproxies", return_value={})
        self.proxies = discovery.start()
        self.addCleanup(discovery.stop)
        factory = patch("polya.providers.openai_api.http.client.HTTPSConnection")
        self.connect = factory.start()
        self.addCleanup(factory.stop)
        self.conn = self.connect.return_value
        self.reply = self.conn.getresponse.return_value.__enter__.return_value
        self.reply.status = 200

    def answer(self, result, items=(), **fields):
        message = {
            "type": "message",
            "role": "assistant",
            "content": [{"type": "output_text", "text": json.dumps(result)}],
        }
        payload = dict(
            id="resp_test",
            model="returned-model",
            status="completed",
            output=[*items, message],
            usage=dict(
                input_tokens=12,
                output_tokens=7,
                total_tokens=19,
                input_tokens_details={"cached_tokens": 8},
                output_tokens_details={"reasoning_tokens": 4},
            ),
        )
        self.reply.read.return_value = json.dumps(dict(payload, **fields)).encode()

    def test_models_get_is_read_only_paginated_and_deduplicated(self):
        a = {"id": "model-a", "object": "model", "created": 10, "owned_by": "example"}
        b = {"id": "ft:example/2?x&y", "object": "model"}
        c = {"id": "model-c", "object": "model"}
        self.reply.read.side_effect = [
            json.dumps({"object": "list", "data": [a, b], "has_more": True, "last_id": b["id"]}).encode(),
            json.dumps({"object": "list", "data": [b, c]}).encode(),
        ]
        with patch("polya.providers.openai_api._post") as inference:
            self.assertEqual(list_models(), [a, b, c])
            inference.assert_not_called()
        self.assertEqual(
            [request.args for request in self.conn.request.call_args_list],
            [("GET", "/v1/models"), ("GET", "/v1/models?after=ft%3Aexample%2F2%3Fx%26y")],
        )
        for request in self.conn.request.call_args_list:
            self.assertIsNone(request.kwargs["body"])
            self.assertEqual(request.kwargs["headers"], {"Authorization": "Bearer test-token"})
        self.assertEqual([c.args[0] for c in self.connect.call_args_list], ["api.openai.com"] * 2)
        self.assertEqual(self.reply.read.call_args.args, ((4 << 20) + 1,))

    def test_models_via_proxy_uses_get_without_payload_or_credentials_in_arguments(self):
        self.proxies.return_value = {"https": "https://proxy-user:proxy-secret@proxy.invalid"}
        with patch("urllib.request.proxy_bypass", return_value=False), patch("subprocess.Popen") as curl:
            proc = curl.return_value.__enter__.return_value
            proc.returncode = 0
            proc.communicate.return_value = (b'{"data":[{"id":"test-model"}]}\n200', b"")
            self.assertEqual(list_models(), [{"id": "test-model"}])
            argv = curl.call_args.args[0]
            self.assertEqual(argv[-1], "https://api.openai.com/v1/models")
            self.assertNotIn("--data-binary", argv)
            self.assertNotIn("--location", argv)
            self.assertNotIn("test-token", str(argv))
            self.assertNotIn("proxy-secret", str(argv))
            self.assertNotIn("OPENAI_API_KEY", curl.call_args.kwargs["env"])
            self.assertIn("--max-filesize", argv)
            self.assertIsNone(proc.communicate.call_args.args[0])
        self.connect.assert_not_called()

    def test_models_errors_never_echo_private_diagnostics_or_follow_redirects(self):
        self.reply.read.return_value = b'{"error":{"message":"bad test-token private detail"}}'
        for code, hint in ((401, "OPENAI_API_KEY"), (403, "权限"), (429, "频繁"), (302, "刷新")):
            with self.subTest(code=code):
                self.reply.status = code
                with self.assertRaisesRegex(RuntimeError, str(code)) as raised:
                    list_models()
                self.assertIn(hint, str(raised.exception))
                self.assertNotIn("private detail", str(raised.exception))
                self.assertNotIn("test-token", str(raised.exception))
        self.assertEqual(self.conn.request.call_count, 4)

    def test_models_reject_malformed_oversize_and_looping_pages_without_partial_results(self):
        for raw in (
            b"bad-json",
            b'{"data":{}}',
            b'{"data":[{}]}',
            b'{"data":[{"id":"ft:test-token"}]}',
            b'{"data":[{"id":"test-token"}]}',
            b'{"data":[{"id":"a"}],"has_more":true}',
            b'{"data":[],"has_more":"false"}',
            b" " * ((4 << 20) + 1),
        ):
            self.reply.read.return_value = raw
            with self.assertRaisesRegex(RuntimeError, "目录"):
                list_models()
        self.conn.request.reset_mock()
        self.reply.read.return_value = b'{"data":[{"id":"a"}],"has_more":true,"last_id":"a"}'
        with self.assertRaisesRegex(RuntimeError, "分页"):
            list_models()
        self.assertEqual(self.conn.request.call_count, 2)

    def test_models_require_a_key_and_share_one_deadline_across_pages(self):
        for value in ("", "bad\nsecret"):
            with patch.dict(os.environ, OPENAI_API_KEY=value), self.assertRaisesRegex(RuntimeError, "OPENAI_API_KEY"):
                list_models()
        self.connect.assert_not_called()
        with (
            patch("polya.providers.openai_api.time.monotonic", side_effect=[0, 1, 11]),
            patch(
                "polya.providers.openai_api._request",
                return_value=(200, dict(data=[{"id": "a"}], has_more=True, last_id="a")),
            ) as request,
        ):
            with self.assertRaisesRegex(RuntimeError, "超时"):
                list_models(timeout=10)
            request.assert_called_once()
            self.assertEqual(request.call_args.kwargs["timeout"], 9)

    def test_models_never_send_after_expiration_or_accept_late_results(self):
        with patch("polya.providers.openai_api.time.monotonic", side_effect=[0, 0, 0, 0, 11]):
            with self.assertRaisesRegex(RuntimeError, "超时"):
                list_models(timeout=10)
        self.conn.request.assert_not_called()
        with (
            patch("polya.providers.openai_api.time.monotonic", side_effect=[0, 1, 12]),
            patch("polya.providers.openai_api._request", return_value=(200, dict(data=[{"id": "a"}]))),
        ):
            with self.assertRaisesRegex(RuntimeError, "超时"):
                list_models(timeout=10)

    def test_request_schema_and_itemized_usage(self):
        expected = {"summary": "已审查", "issues": []}
        self.answer(expected, [{"type": "reasoning"}])
        receipt = Mock()
        result, usage = responses_call(
            "referee", "审查材料", SCHEMAS["referee"], model="chosen-model", reasoning_effort="medium", on_usage=receipt
        )
        self.assertEqual(result, expected)
        self.assertEqual(
            usage, dict(input_tokens=12, output_tokens=7, total_tokens=19, cached_input_tokens=8, reasoning_tokens=4)
        )
        receipt.assert_called_once_with(dict(response_id="resp_test", model="returned-model", usage=usage))
        self.connect.assert_called_once_with("api.openai.com", timeout=15)
        args, kwargs = self.conn.request.call_args
        self.assertEqual(args, ("POST", "/v1/responses"))
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-token")
        body = json.loads(kwargs["body"])
        self.assertEqual(
            body["text"]["format"], dict(type="json_schema", name="referee", strict=True, schema=SCHEMAS["referee"])
        )
        self.assertEqual(body["reasoning"], {"effort": "medium"})
        self.assertEqual(body["model"], "chosen-model")
        self.assertEqual(body["input"], "审查材料")
        self.assertFalse(body["store"])
        self.assertNotIn("tools", body)

    def test_usage_preserves_reads_and_write_lifetimes_without_double_counting(self):
        base = dict(input_tokens=12000, output_tokens=5, total_tokens=12005)
        writes = dict(ttl_30m_tokens=3000, ttl_12h_tokens=4000)
        details = dict(cached_tokens=4000, cache_write_tokens_details=writes)
        expected = dict(
            base,
            cached_input_tokens=4000,
            cache_write_tokens=7000,
            cache_write_30m_tokens=3000,
            cache_write_12h_tokens=4000,
        )
        for supplied, flattened in (
            (dict(details, cache_write_tokens=7000), expected),
            (details, expected),
            (dict(cache_write_tokens=0), dict(base, cache_write_tokens=0)),
            ({}, base),
        ):
            with self.subTest(supplied=supplied):
                self.answer(dict(summary="ok", issues=[]), usage=dict(base, input_tokens_details=supplied))
                receipt = Mock()
                _, usage = responses_call("referee", "sample", SCHEMAS["referee"], model="m", on_usage=receipt)
                self.assertEqual(usage, flattened)
                receipt.assert_called_once_with(dict(response_id="resp_test", model="returned-model", usage=usage))

    def test_invalid_usage_never_releases_a_reservation_through_the_callback(self):
        base = dict(input_tokens=12, output_tokens=7, total_tokens=19)
        writes = dict(ttl_30m_tokens=1, ttl_12h_tokens=2)
        invalid_details = [
            [],
            None,
            "invalid",
            dict(cache_write_tokens=1),
            dict(cache_write_tokens_details=[]),
            dict(cache_write_tokens_details=dict(ttl_30m_tokens=0)),
            dict(cache_write_tokens_details=dict(ttl_12h_tokens=2)),
            dict(cache_write_tokens_details=writes, cache_write_tokens=4),
            dict(cache_write_tokens_details=writes, cached_tokens=10),
            dict(cached_tokens=13),
        ]
        for value in (-1, 0.0, False, "0", None):
            invalid_details.extend(
                (
                    dict(cache_write_tokens=value),
                    dict(cached_tokens=value),
                    dict(cache_write_tokens_details=dict(writes, ttl_30m_tokens=value)),
                    dict(cache_write_tokens_details=dict(writes, ttl_12h_tokens=value)),
                )
            )
        invalid = [dict(base, input_tokens_details=d) for d in invalid_details]
        invalid.extend(
            (
                dict(base, total_tokens=20),
                dict(base, input_tokens=12.0),
                dict(base, output_tokens_details={"reasoning_tokens": 8}),
            )
        )
        for raw in invalid:
            with self.subTest(raw=raw):
                self.answer(dict(summary="ok", issues=[]), usage=raw)
                receipt = Mock()
                _, usage = responses_call("referee", "sample", SCHEMAS["referee"], model="m", on_usage=receipt)
                self.assertIsNone(usage)
                receipt.assert_not_called()

    def test_search_uses_observed_queries_and_opened_urls(self):
        url = "https://example.org/original"
        source = dict(
            id="S1",
            target_id="public",
            title="Source",
            url=url,
            locator="Theorem 1",
            version="v1",
            mapping="Methods",
            excerpt="The theorem",
            access="full_text",
            relation="related",
        )
        result = dict(
            summary="Found it",
            search="searched",
            queries=["invented"],
            sources=[source, dict(source, id="S2", url=url + "/unopened")],
        )
        events = [
            {"type": "web_search_call", "status": "completed", "action": a}
            for a in [
                {"type": "search", "queries": ["exact DOI"], "sources": [{"url": url + "/unopened"}]},
                {"type": "open_page", "url": url},
            ]
        ]
        self.answer(result, events)
        result, _ = responses_call("search", "public terms", SCHEMAS["search"], model="m", web_search=True)
        self.assertEqual(result["queries"], ["exact DOI"])
        self.assertEqual([s["access"] for s in result["sources"]], ["full_text", "unavailable"])
        body = json.loads(self.conn.request.call_args.kwargs["body"])
        self.assertEqual(body["tools"], [{"type": "web_search"}])
        self.assertNotIn("reasoning", body)

    def test_pdf_page_links_keep_evidence_for_the_opened_document(self):
        pdf = "https://arxiv.org/pdf/1511.06301"
        publisher = "https://example.org/paper.pdf?edition=1"
        links = [
            pdf + "#page=4",
            pdf + ".pdf#page=23",
            pdf + "v1#page=4",
            pdf.replace("/pdf/", "/abs/") + "#page=4",
            publisher + "#page=8",
            publisher.replace("=1", "=2") + "#page=8",
            "https://example.org/article#page=3",
        ]
        sources = [
            dict(
                id=str(i),
                target_id="public",
                title="Paper",
                url=url,
                locator="Result",
                version="v1",
                mapping="A result",
                excerpt="Conditions",
                access="full_text",
                relation="related",
            )
            for i, url in enumerate(links)
        ]
        events = [
            dict(type="web_search_call", status="completed", action=dict(type="open_page", url=url))
            for url in (pdf, publisher, "https://example.org/article")
        ]
        self.answer(dict(summary="Located", search="searched", queries=[], sources=sources), events)
        result, _ = responses_call("search", "public terms", SCHEMAS["search"], model="m", web_search=True)
        self.assertEqual([s["url"] for s in result["sources"]], links)
        self.assertEqual(
            [s["access"] for s in result["sources"]],
            ["full_text", "full_text", "unavailable", "unavailable", "full_text", "unavailable", "unavailable"],
        )

    def test_usage_survives_invalid_output_and_diagnostics_do_not_echo_secrets(self):
        receipt = Mock()
        self.answer({}, status="incomplete")
        with self.assertRaisesRegex(RuntimeError, "未完成"):
            responses_call("referee", "private text", SCHEMAS["referee"], model="m", on_usage=receipt)
        self.assertEqual(receipt.call_args.args[0]["usage"]["total_tokens"], 19)
        self.reply.status = 401
        self.reply.read.return_value = b'{"error":{"message":"bad test-token private text"}}'
        with self.assertRaisesRegex(RuntimeError, "401") as failure:
            responses_call("referee", "private text", SCHEMAS["referee"], model="m")
        self.assertNotIn("test-token", str(failure.exception))
        self.assertNotIn("private text", str(failure.exception))
        self.assertEqual(self.conn.request.call_count, 2)
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            with self.assertRaisesRegex(RuntimeError, "OPENAI_API_KEY"):
                responses_call("referee", "private text", SCHEMAS["referee"], model="m")
        self.assertEqual(self.conn.request.call_count, 2)

    def test_proxy_sends_private_input_through_stdin_and_auth_header_descriptor(self):
        proxy = "socks5h://proxy-user:proxy-secret@127.0.0.1:1080"
        prompt = "private manuscript"
        self.proxies.return_value = {"https": proxy}
        self.answer({"summary": "ok", "issues": []})
        proc = MagicMock()
        proc.__enter__.return_value = proc
        proc.returncode = 0
        proc.communicate.return_value = self.reply.read.return_value + b"\n200", b""

        def launch(argv, **options):
            self.assertNotIn("proxy-secret", " ".join(argv))
            self.assertNotIn("test-token", " ".join(argv))
            self.assertNotIn(prompt, " ".join(argv))
            self.assertEqual(options["env"]["https_proxy"], proxy)
            self.assertNotIn("OPENAI_API_KEY", options["env"])
            reference = next(arg for arg in argv if arg.startswith("@/dev/fd/"))
            fd = int(reference.rsplit("/", 1)[1])
            self.assertIn(fd, options["pass_fds"])
            with open(reference[1:], "rb") as header:
                self.assertIn(b"Authorization: Bearer test-token", header.read())
            return proc

        with (
            patch("urllib.request.proxy_bypass", return_value=False),
            patch("subprocess.Popen", side_effect=launch) as curl,
        ):
            result, usage = responses_call("referee", prompt, SCHEMAS["referee"], model="m")
        curl.assert_called_once()
        self.connect.assert_not_called()
        first_send = proc.communicate.call_args_list[0]
        body = first_send.kwargs["input"] if "input" in first_send.kwargs else first_send.args[0]
        self.assertEqual(json.loads(body)["input"], prompt)
        self.assertEqual(result["summary"], "ok")
        self.assertEqual(usage["total_tokens"], 19)

    def test_no_proxy_sends_request_directly(self):
        self.proxies.return_value = {"https": "socks5://127.0.0.1:1080", "no": "api.openai.com"}
        self.answer({"summary": "ok", "issues": []})
        with patch("urllib.request.proxy_bypass", return_value=True), patch("subprocess.Popen") as curl:
            responses_call("referee", "sample", SCHEMAS["referee"], model="m")
        self.connect.assert_called_once()
        curl.assert_not_called()

    def test_direct_connect_timeout_and_dns_diagnostics(self):
        for failure, hint in ((socket.timeout("private detail"), "超时"), (socket.gaierror("private detail"), "DNS")):
            with self.subTest(error=type(failure).__name__):
                self.conn.connect.side_effect = failure
                with self.assertRaisesRegex(RuntimeError, hint) as raised:
                    responses_call("referee", "private manuscript", SCHEMAS["referee"], model="m")
                self.assertNotIn("private detail", str(raised.exception))
        self.conn.request.assert_not_called()

    def test_cancelling_proxy_transfer_stops_process_without_resending(self):
        self.proxies.return_value = {"https": "socks5://127.0.0.1:1080"}
        cancelled = threading.Event()
        with patch("urllib.request.proxy_bypass", return_value=False), patch("subprocess.Popen") as curl:
            proc = curl.return_value
            proc.__enter__.return_value = proc
            proc.poll.return_value = None

            def interrupt_transfer(input=None, timeout=None):
                if input is not None:
                    cancelled.set()
                    raise subprocess.TimeoutExpired("curl", timeout)
                return b"", b""

            proc.communicate.side_effect = interrupt_transfer
            with self.assertRaises(Cancelled):
                responses_call("referee", "private", SCHEMAS["referee"], cancelled, model="m")
            proc.kill.assert_called_once()
            curl.assert_called_once()

    def test_proxy_reports_connection_certificate_and_api_errors_without_leaking_data(self):
        self.proxies.return_value = {"https": "socks5://127.0.0.1:1080"}
        detail = b"test-token private manuscript"
        errors = ((7, 0, "代理|连接"), (60, 0, "证书"), (0, 401, "401"))
        for exit_code, http_code, message in errors:
            with (
                self.subTest(exit_code=exit_code, http_code=http_code),
                patch("urllib.request.proxy_bypass", return_value=False),
                patch("subprocess.Popen") as curl,
            ):
                proc = curl.return_value
                proc.__enter__.return_value = proc
                proc.returncode = exit_code
                raw = json.dumps({"error": {"message": detail.decode()}}).encode()
                proc.communicate.return_value = (raw + f"\n{http_code:03d}".encode(), detail)
                with self.assertRaisesRegex(RuntimeError, message) as failure:
                    responses_call("referee", "private manuscript", SCHEMAS["referee"], model="m")
                self.assertNotIn("test-token", str(failure.exception))
                self.assertNotIn("private manuscript", str(failure.exception))
                curl.assert_called_once()
        self.connect.assert_not_called()

    def test_cancelling_interrupts_response_read(self):
        cancelled, interrupted = threading.Event(), threading.Event()

        def awaiting_response():
            cancelled.set()
            self.assertTrue(interrupted.wait(2))
            raise ConnectionResetError()

        self.reply.read.side_effect = awaiting_response
        self.conn.sock.shutdown.side_effect = lambda _: interrupted.set()
        with self.assertRaises(Cancelled):
            responses_call("referee", "instructions", SCHEMAS["referee"], cancelled, model="m")
        self.conn.sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
        self.conn.request.assert_called_once()
