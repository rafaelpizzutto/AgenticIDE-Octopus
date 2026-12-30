"""Tests for maestro.server: read only, loopback only, strict headers."""

import http.client
import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from maestro import server as server_mod


class ServerTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls._old_home = os.environ.get("MAESTRO_HOME")
        home = Path(cls._tmp.name) / "home"
        home.mkdir(mode=0o700)
        os.environ["MAESTRO_HOME"] = str(home)
        cls.home = home
        cls.server = server_mod.make_server(home, 0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        if cls._old_home is None:
            os.environ.pop("MAESTRO_HOME", None)
        else:
            os.environ["MAESTRO_HOME"] = cls._old_home
        cls._tmp.cleanup()

    def request(self, method, path, host=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            if host is not False:
                conn.putheader("Host", "127.0.0.1:%d" % self.port if host is None else host)
            if body is not None:
                conn.putheader("Content-Length", str(len(body)))
            conn.endheaders(body)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
        finally:
            conn.close()

    # ---- binding ---------------------------------------------------------
    def test_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertNotEqual(self.port, 0)

    def test_rejects_bad_port(self):
        for bad in (-1, 70000, "8787", True):
            with self.assertRaises(ValueError):
                server_mod.make_server(self.home, bad)

    # ---- static and api --------------------------------------------------
    def test_index_and_assets(self):
        for path, ctype in (("/", "text/html"), ("/app.js", "text/javascript"), ("/style.css", "text/css")):
            status, headers, body = self.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertTrue(headers["content-type"].startswith(ctype), path)
            self.assertTrue(body, path)

    def test_index_has_no_inline_script_or_style(self):
        _, _, body = self.request("GET", "/")
        text = body.decode("utf-8")
        self.assertNotIn("<style", text)
        self.assertNotIn("style=", text)
        self.assertNotIn("onclick", text)
        self.assertIn('<script src="/app.js"', text)

    def test_app_never_uses_inner_html(self):
        _, _, body = self.request("GET", "/app.js")
        text = body.decode("utf-8")
        self.assertNotIn("innerHTML", text)
        self.assertNotIn("outerHTML", text)
        self.assertNotIn("insertAdjacentHTML", text)
        self.assertNotIn("eval(", text)

    def test_query_string_is_ignored(self):
        status, _, _ = self.request("GET", "/app.js?v=1")
        self.assertEqual(status, 200)

    def test_api_version(self):
        status, headers, body = self.request("GET", "/api/version")
        self.assertEqual(status, 200)
        self.assertTrue(headers["content-type"].startswith("application/json"))
        payload = json.loads(body)
        self.assertIn("version", payload)
        self.assertTrue(payload["read_only"])

    def test_api_board_shape(self):
        status, _, body = self.request("GET", "/api/board")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertIn("columns", payload)
        self.assertIn("problems", payload)
        self.assertIsInstance(payload["problems"], list)

    def test_api_sessions_shape(self):
        status, _, body = self.request("GET", "/api/sessions")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertIsInstance(payload["sessions"], list)
        self.assertIsInstance(payload["problems"], list)

    def test_head_has_no_body(self):
        status, headers, body = self.request("HEAD", "/")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertIn("content-security-policy", headers)

    def test_unknown_path_is_404(self):
        for path in ("/nope", "/api", "/api/board/x", "/server.py", "/web/app.js"):
            status, _, _ = self.request("GET", path)
            self.assertEqual(status, 404, path)

    # ---- security headers ------------------------------------------------
    def test_csp_and_security_headers(self):
        for path in ("/", "/app.js", "/api/board", "/missing"):
            _, headers, _ = self.request("GET", path)
            csp = headers.get("content-security-policy", "")
            self.assertIn("default-src 'self'", csp, path)
            self.assertIn("frame-ancestors 'none'", csp, path)
            self.assertNotIn("unsafe-inline", csp, path)
            self.assertNotIn("unsafe-eval", csp, path)
            self.assertEqual(headers.get("x-content-type-options"), "nosniff", path)
            self.assertNotIn("access-control-allow-origin", headers, path)

    def test_no_cors_even_with_origin(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", "/api/board", headers={"Origin": "http://evil.example"})
            resp = conn.getresponse()
            resp.read()
            self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        finally:
            conn.close()

    # ---- host header -----------------------------------------------------
    def test_accepts_localhost_names(self):
        for host in ("127.0.0.1:%d" % self.port, "localhost:%d" % self.port):
            status, _, _ = self.request("GET", "/api/version", host=host)
            self.assertEqual(status, 200, host)

    def test_rejects_foreign_host_header(self):
        for host in ("evil.example", "evil.example:%d" % self.port, "127.0.0.1",
                     "127.0.0.1:1", "localhost.evil.example:%d" % self.port, ""):
            status, _, body = self.request("GET", "/api/board", host=host)
            self.assertEqual(status, 403, host)
            self.assertNotIn(b"columns", body)

    def test_rejects_missing_host_header(self):
        status, _, _ = self.request("GET", "/", host=False)
        self.assertEqual(status, 403)

    # ---- methods ---------------------------------------------------------
    def test_other_methods_are_405(self):
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS", "TRACE", "PROPFIND"):
            status, headers, _ = self.request(method, "/api/board", body=b"{}")
            self.assertEqual(status, 405, method)
            self.assertEqual(headers.get("allow"), "GET, HEAD", method)

    # ---- path traversal --------------------------------------------------
    def test_path_traversal_is_404(self):
        paths = (
            "/../server.py",
            "/..%2fserver.py",
            "/%2e%2e/%2e%2e/etc/passwd",
            "/web/../server.py",
            "/app.js/../../server.py",
            "//etc/passwd",
            "/....//....//etc/passwd",
            "/%2fetc%2fpasswd",
            "/app.js%00.html",
            "/style.css/..",
            "/index.html/",
        )
        for path in paths:
            status, _, body = self.request("GET", path)
            self.assertEqual(status, 404, path)
            self.assertNotIn(b"root:", body)
            self.assertNotIn(b"import", body)

    def test_raw_socket_traversal(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            req = "GET /../../../../etc/passwd HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nConnection: close\r\n\r\n" % self.port
            sock.sendall(req.encode("ascii"))
            data = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
        self.assertTrue(data.startswith(b"HTTP/1.1 404"), data[:40])
        self.assertNotIn(b"root:", data)


if __name__ == "__main__":
    unittest.main()
