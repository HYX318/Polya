"""Exercise the launcher with a real data lock and no dependency on host port availability."""

import errno
import fcntl
import io
import json
import os
import sys
import unittest
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

from polya.cli import instance
from polya.cli import main as cli


def occupied():
    return OSError(errno.EADDRINUSE, "Address already in use")


class ServerStartup(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.data = Path(stack.enter_context(TemporaryDirectory()))
        self.out = stack.enter_context(redirect_stdout(io.StringIO()))
        self.err = stack.enter_context(redirect_stderr(io.StringIO()))
        stack.enter_context(patch("os.umask"))
        stack.enter_context(patch.object(cli, "load_project_env"))
        stack.enter_context(patch.object(cli, "configured_provider"))
        stack.enter_context(patch.object(cli, "version", return_value="current"))
        self.app = stack.enter_context(patch.object(cli, "Application"))
        self.app.return_value.token = "test-session-secret"
        self.app.return_value.research.engine = "current"
        self.browser = stack.enter_context(patch.object(cli.threading, "Thread"))
        self.reopen = stack.enter_context(patch.object(cli, "open_browser"))
        self.http = stack.enter_context(patch.object(instance, "HTTPConnection"))
        self.response = self.http.return_value.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"token":"test-session-secret"}'
        self.listen = stack.enter_context(patch.object(cli, "ThreadingHTTPServer"))
        self.server = self.listen.return_value
        self.server.__enter__.return_value = self.server
        self.info = self.data / "server-info.json"
        self.lock = self.data / "server.lock"

    def launch(self, *args):
        with patch.object(sys, "argv", ["polya", "--data", str(self.data), *args]):
            cli.main()

    @contextmanager
    def running(self, engine="current"):
        self.server.server_port = 54001
        self.server.app = self.app.return_value
        self.server.app.research.engine = engine
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with instance.announce(self.info, self.server):
                yield

    def test_available_default_opens_editor_on_loopback_only(self):
        self.server.server_port = 8765
        self.launch()
        self.listen.assert_called_once_with(("127.0.0.1", 8765), cli.Handler)
        self.browser.assert_called_once_with(target=cli.open_browser, args=("http://127.0.0.1:8765",), daemon=True)
        self.assertEqual(self.err.getvalue(), "")

    def test_research_opens_actual_fallback_port(self):
        self.listen.side_effect = [occupied(), self.server]
        self.server.server_port = 8766
        self.launch("--research")
        url = "http://127.0.0.1:8766/research.html"
        self.assertEqual(self.listen.call_args_list, [call(("127.0.0.1", p), cli.Handler) for p in (8765, 8766)])
        self.browser.assert_called_once_with(target=cli.open_browser, args=(url,), daemon=True)
        self.browser.return_value.start.assert_called_once()
        self.assertIn(url, self.out.getvalue())
        self.assertIn("8765", self.err.getvalue())
        self.server.serve_forever.assert_called_once()

    def test_both_ports_busy_uses_system_assignment_without_opening_browser(self):
        self.listen.side_effect = [occupied(), occupied(), self.server]
        self.server.server_port = 52345
        self.launch("--research", "--no-browser")
        self.assertEqual(self.listen.call_args_list, [call(("127.0.0.1", p), cli.Handler) for p in (8765, 8766, 0)])
        self.assertIn("http://127.0.0.1:52345/research.html", self.out.getvalue())
        self.browser.assert_not_called()

    def test_explicit_zero_skips_preferred_ports(self):
        self.server.server_port = 50123
        self.launch("--port", "0", "--no-browser")
        self.listen.assert_called_once_with(("127.0.0.1", 0), cli.Handler)
        self.assertIn("http://127.0.0.1:50123", self.out.getvalue())
        self.assertEqual(self.err.getvalue(), "")

    def test_explicit_default_is_strict_and_gives_recovery_command(self):
        self.listen.side_effect = occupied()
        with self.assertRaises(SystemExit) as error:
            self.launch("--research", "--port", "8765")
        self.assertEqual(error.exception.code, 1)
        self.listen.assert_called_once_with(("127.0.0.1", 8765), cli.Handler)
        self.assertIn("8765 已被占用", self.err.getvalue())
        self.assertIn("--port 0", self.err.getvalue())
        self.app.assert_not_called()
        self.browser.assert_not_called()

    def test_permission_error_does_not_change_ports(self):
        self.listen.side_effect = PermissionError(errno.EACCES, "Permission denied")
        with self.assertRaises(SystemExit):
            self.launch()
        self.listen.assert_called_once()
        self.assertIn("Permission denied", self.err.getvalue())
        self.assertNotIn("已被占用", self.err.getvalue())

    def test_locked_data_directory_is_reported_before_binding(self):
        with self.lock.open("a") as lock, patch.object(instance.time, "monotonic", side_effect=[0, 2]):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(SystemExit):
                self.launch("--research")
        self.assertIn("此数据目录已有运行中的", self.err.getvalue())
        self.listen.assert_not_called()
        self.app.assert_not_called()
        self.http.assert_not_called()

    def test_repeat_launch_reopens_requested_page_and_preserves_owner(self):
        with self.running():
            original = self.info.read_bytes()
            self.assertNotIn(b"test-session-secret", original)
            self.launch("--research")
            self.launch("--port", "54001")
            self.assertEqual(self.info.read_bytes(), original)
            self.assertEqual(
                self.reopen.call_args_list,
                [call("http://127.0.0.1:54001/research.html"), call("http://127.0.0.1:54001")],
            )
        self.assertIn("已在运行", self.out.getvalue())
        self.assertNotIn("test-session-secret", self.out.getvalue())
        self.http.assert_called_with("127.0.0.1", 54001, timeout=0.6)
        self.http.return_value.request.assert_called_with("GET", "/api/research/session")
        self.http.return_value.close.assert_called()
        self.assertFalse(self.info.exists())
        self.listen.assert_not_called()
        self.app.assert_not_called()
        self.browser.assert_not_called()

    def test_repeat_no_browser_uses_running_port_even_for_zero(self):
        with self.running():
            self.launch("--research", "--no-browser", "--port", "0")
        self.assertIn("http://127.0.0.1:54001/research.html", self.out.getvalue())
        self.assertNotIn("Ctrl-C", self.out.getvalue())
        self.reopen.assert_not_called()
        self.listen.assert_not_called()

    def test_reuse_requires_matching_engine_and_explicit_port(self):
        with self.running("earlier"), self.assertRaises(SystemExit):
            self.launch("--research")
        self.assertIn("代码已更新", self.err.getvalue())
        self.assertIn(str(os.getpid()), self.err.getvalue())
        with self.running(), self.assertRaises(SystemExit):
            self.launch("--port", "9000")
        self.assertIn("不能再监听端口 9000", self.err.getvalue())
        self.reopen.assert_not_called()
        self.listen.assert_not_called()

    def test_wrong_session_or_unavailable_service_never_opens_a_page(self):
        with self.running():
            for status, body in [(200, b'{"token":"some-other-server"}'), (302, b""), (200, b"not-json"), (200, b"[]")]:
                self.response.status = status
                self.response.read.return_value = body
                with (
                    self.subTest(status=status, body=body),
                    patch.object(instance.time, "monotonic", side_effect=[0, 2]),
                    self.assertRaises(SystemExit),
                ):
                    self.launch()
            self.http.side_effect = TimeoutError()
            with patch.object(instance.time, "monotonic", side_effect=[0, 2]), self.assertRaises(SystemExit):
                self.launch()
        self.listen.assert_not_called()
        self.reopen.assert_not_called()
        self.assertNotIn("some-other-server", self.err.getvalue())

    def test_malformed_metadata_never_selects_host_or_port(self):
        with self.running():
            info = json.loads(self.info.read_bytes())
            for port in (False, 0, 65536, "//other-host", None):
                self.info.write_text(json.dumps(dict(info, port=port)))
                self.assertIsNone(instance._identify(self.info))
        self.http.assert_not_called()

    def test_second_launcher_waits_until_owner_announces_port(self):
        with self.running():
            original = self.info.read_bytes()
            self.info.unlink()
            with patch.object(instance.time, "sleep", side_effect=lambda _: self.info.write_bytes(original)):
                self.launch("--research")
        self.reopen.assert_called_once_with("http://127.0.0.1:54001/research.html")
        self.listen.assert_not_called()

    def test_stale_metadata_ignored_on_startup_and_cleared_on_ctrl_c(self):
        self.info.write_text("stale")
        self.server.server_port = 51001

        def stop():
            self.assertEqual(json.loads(self.info.read_bytes())["port"], 51001)
            raise KeyboardInterrupt

        self.server.serve_forever.side_effect = stop
        self.launch("--no-browser")
        self.assertFalse(self.info.exists())
        self.http.assert_not_called()
        self.listen.assert_called_once()
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_invalid_port_is_a_usage_error(self):
        for value in ("-1", "65536"):
            with self.subTest(value=value), self.assertRaises(SystemExit) as error:
                self.launch("--port", value)
            self.assertEqual(error.exception.code, 2)
        self.listen.assert_not_called()
