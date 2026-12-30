"""Regression tests for the review round of v0.1. Synthetic data only."""

import http.client
import io
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from maestro import board, cli, doctor, home, review, server as server_mod, sessions, tickets
from maestro.adapters import AdapterError, claude_code, codex

ROOT = Path(__file__).resolve().parent.parent
POSIX_SH = os.name == "posix" and shutil.which("sh") is not None


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class TempEnv(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "mhome"
        self._env = mock.patch.dict(os.environ, {"MAESTRO_HOME": str(self.home)})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        for dirpath, dirnames, _ in os.walk(self.root):
            for d in dirnames:
                try:
                    os.chmod(os.path.join(dirpath, d), 0o700)
                except OSError:
                    pass
        self._tmp.cleanup()


# ---------------------------------------------------------------- installer
@unittest.skipUnless(POSIX_SH, "needs a POSIX shell")
class InstallerTest(TempEnv):
    def install(self, clone, extra_env=None):
        env = {"HOME": str(self.root / "fakehome"), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "MAESTRO_HOME": str(self.root / "state")}
        env.update(extra_env or {})
        (self.root / "fakehome").mkdir(exist_ok=True)
        return subprocess.run(["sh", str(clone / "install.sh")], env=env, cwd=str(self.root),
                              capture_output=True, text=True, timeout=60)

    def copy_clone(self, name):
        clone = self.root / name
        clone.mkdir()
        shutil.copy2(ROOT / "install.sh", clone / "install.sh")
        shutil.copytree(ROOT / "maestro", clone / "maestro",
                        ignore=shutil.ignore_patterns("__pycache__"))
        return clone

    def test_launcher_never_imports_from_cwd(self):
        clone = self.copy_clone("clone")
        res = self.install(clone)
        self.assertEqual(res.returncode, 0, res.stderr)
        launcher = self.root / "fakehome" / ".local" / "bin" / "agenticide-octopus"
        self.assertIn(" -I ", launcher.read_text())
        evil = self.root / "evil"
        (evil / "maestro").mkdir(parents=True)
        payload = "import sys\nprint('PLANTED')\nsys.exit(7)\n"
        for name in ("json.py", "argparse.py", "re.py", "maestro/__init__.py"):
            (evil / name).write_text(payload)
        env = dict(os.environ, PYTHONPATH=str(evil), MAESTRO_HOME=str(self.root / "state"))
        res = subprocess.run([str(launcher), "--version"], cwd=str(evil), env=env,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("PLANTED", res.stdout + res.stderr)
        self.assertIn("agenticide-octopus", res.stdout)

    def test_refuses_clone_path_with_shell_characters(self):
        clone = self.copy_clone("x$(touch pwned)")
        res = self.install(clone)
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse((self.root / "pwned").exists())
        self.assertFalse((self.root / "fakehome" / ".local" / "bin" / "agenticide-octopus").exists())

    def test_refuses_python_with_quote(self):
        clone = self.copy_clone("clone")
        odd = self.root / "py'x"
        odd.mkdir()
        (odd / "python3").symlink_to(sys.executable)
        res = self.install(clone, {"PYTHON": str(odd / "python3")})
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse((self.root / "fakehome" / ".local" / "bin" / "agenticide-octopus").exists())

    def test_refuses_symlinked_target(self):
        clone = self.copy_clone("clone")
        bindir = self.root / "fakehome" / ".local" / "bin"
        bindir.mkdir(parents=True)
        victim = self.root / "victim"
        victim.write_text("agenticide-octopus launcher\nkeep")
        (bindir / "agenticide-octopus").symlink_to(victim)
        res = self.install(clone)
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(victim.read_text(), "agenticide-octopus launcher\nkeep")

    def test_dangling_symlink_target_refused(self):
        clone = self.copy_clone("clone")
        bindir = self.root / "fakehome" / ".local" / "bin"
        bindir.mkdir(parents=True)
        (bindir / "agenticide-octopus").symlink_to(self.root / "nowhere")
        res = self.install(clone)
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse((self.root / "nowhere").exists())


# ---------------------------------------------------------------- server
class ServerRegressionTest(TempEnv):
    def start(self, srv):
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def make_home(self, path, adapters):
        path.mkdir(mode=0o700)
        os.chmod(path, 0o700)
        (path / "config.json").write_text(json.dumps({"adapters": adapters}))
        return path

    def get(self, port, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            h = {"Host": "127.0.0.1:%d" % port}
            h.update(headers or {})
            conn.request("GET", path, headers=h)
            resp = conn.getresponse()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
        finally:
            conn.close()

    def test_config_comes_from_server_home_not_env(self):
        home_a = self.make_home(self.root / "a", ["demo"])
        self.make_home(self.root / "b", [])
        with mock.patch.dict(os.environ, {"MAESTRO_HOME": str(self.root / "b")}):
            port = self.start(server_mod.make_server(home_a, 0))
            _, _, body = self.get(port, "/api/sessions")
        self.assertGreater(len(json.loads(body)["sessions"]), 0)

    def test_board_never_runs_adapters(self):
        home_a = self.make_home(self.root / "a", ["demo"])
        port = self.start(server_mod.make_server(home_a, 0))
        with mock.patch.object(sessions, "list_sessions", side_effect=AssertionError("adapter ran")) as m:
            status, _, body = self.get(port, "/api/board")
        self.assertEqual(status, 200)
        self.assertEqual(m.call_count, 0)
        self.assertNotIn(b"adapter ran", body)

    def test_session_cache_single_flight(self):
        calls = []
        lock = threading.Lock()

        def slow_loader(home_path):
            with lock:
                calls.append(1)
            time.sleep(0.2)
            return [{"id": "s1"}], []

        cache = server_mod.SessionCache(self.root, ttl=10.0, loader=slow_loader)
        threads = [threading.Thread(target=cache.get) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(calls), 1)
        cache.ttl = 0
        cache.get()
        self.assertEqual(len(calls), 2)

    def test_many_requests_run_adapter_once(self):
        home_a = self.make_home(self.root / "a", ["demo"])
        srv = server_mod.make_server(home_a, 0)
        port = self.start(srv)
        for _ in range(10):
            self.assertEqual(self.get(port, "/api/sessions")[0], 200)
        self.assertEqual(srv.session_cache.runs, 1)

    def test_cross_site_requests_refused(self):
        home_a = self.make_home(self.root / "a", ["demo"])
        srv = server_mod.make_server(home_a, 0)
        port = self.start(srv)
        bad = (
            {"Origin": "http://evil.example"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
            {"Origin": "null"},
            {"Origin": "http://127.0.0.1:1"},
        )
        for headers in bad:
            status, hdrs, body = self.get(port, "/api/sessions", headers)
            self.assertEqual(status, 403, headers)
            self.assertIn("content-security-policy", hdrs)
            self.assertNotIn(b"sessions", body)
        self.assertEqual(srv.session_cache.runs, 0)
        for headers in ({"Origin": "http://127.0.0.1:%d" % port}, {"Sec-Fetch-Site": "same-origin"},
                        {"Sec-Fetch-Site": "none"}):
            self.assertEqual(self.get(port, "/api/board", headers)[0], 200, headers)

    def test_index_html_alias_is_404(self):
        port = self.start(server_mod.make_server(self.make_home(self.root / "a", []), 0))
        self.assertEqual(self.get(port, "/index.html")[0], 404)

    def test_malformed_request_gets_json_with_headers(self):
        port = self.start(server_mod.make_server(self.make_home(self.root / "a", []), 0))
        with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
            sock.sendall(b"GARBAGE<script>x</script>\r\n\r\n")
            data = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
        head, _, body = data.partition(b"\r\n\r\n")
        self.assertIn(b"Content-Security-Policy", head)
        self.assertIn(b"nosniff", head)
        self.assertIn(b"application/json", head)
        self.assertNotIn(b"<script>", data)
        self.assertIn(b"error", body)

    def test_timeout_and_connection_cap(self):
        self.assertEqual(server_mod.MaestroHandler.timeout, 10)
        srv = server_mod.make_server(self.make_home(self.root / "a", []), 0)
        srv._slots = threading.BoundedSemaphore(1)
        port = self.start(srv)
        idle = socket.create_connection(("127.0.0.1", port), timeout=10)
        try:
            idle.sendall(b"GET / HT")  # half a request line holds the only slot
            time.sleep(0.3)
            with socket.create_connection(("127.0.0.1", port), timeout=10) as second:
                second.sendall(b"GET / HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n" % port)
                data = second.recv(4096)
            self.assertTrue(data.startswith(b"HTTP/1.1 503"), data[:40])
            self.assertIn(b"Content-Security-Policy", data)
        finally:
            idle.close()


# ---------------------------------------------------------------- sessions and adapters
class SessionPrivacyTest(TempEnv):
    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root ignores permissions")
    def test_permission_denied_does_not_leak_path(self):
        codex_home = self.root / "codexhome"
        (codex_home / "sessions").mkdir(parents=True)
        os.chmod(codex_home, 0)
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(codex_home)}):
            _, problems = sessions.list_sessions({"adapters": ["codex"]})
        self.assertEqual(len(problems), 1)
        self.assertNotIn("/", problems[0])
        self.assertNotIn(str(self.root), problems[0])

    def test_generic_exception_text_is_not_forwarded(self):
        class Bad:
            NAME = "bad"

            @staticmethod
            def list_sessions():
                raise OSError("secret at /srv/private/thing")

        class BadAdapterError:
            NAME = "bad2"

            @staticmethod
            def list_sessions():
                raise AdapterError("cannot open /srv/private/other")

        _, problems = sessions.list_sessions({"adapters": ["bad", "bad2"]},
                                             registry={"bad": Bad, "bad2": BadAdapterError})
        self.assertEqual(problems, ["adapter bad failed: OSError", "adapter bad2 failed: AdapterError"])

    def test_run_fixed_missing_program_has_no_path(self):
        from maestro.adapters import run_fixed

        with self.assertRaises(AdapterError) as ctx:
            run_fixed([str(self.root / "no-such-program")])
        self.assertNotIn("/", str(ctx.exception))

    def test_clean_strips_bidi_and_zero_width(self):
        self.assertEqual(sessions._clean("safe \u202egnp.exe"), "safe gnp.exe")
        self.assertEqual(sessions._clean("a\u200bb\u2028c\x85d"), "ab cd")

    def test_claude_adapter_keeps_only_explicit_fields(self):
        raw = json.dumps([{"id": "s1", "summary": "private client task", "description": "secret",
                           "project": "/srv/acme/private", "startedAt": "2026-01-01T00:00:00Z"}])
        item = claude_code.parse(raw)[0]
        self.assertEqual(item["name"], "s1")
        self.assertEqual(item["cwd_name"], "")
        self.assertEqual(item["updated_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(item["engine"], "claude_code")
        self.assertEqual(review.model_family(item["engine"]), review.model_family("claude"))

    def test_codex_cap_keeps_newest(self):
        root = self.root / "sessions"
        old = root / "2025" / "01" / "01"
        new = root / "2026" / "12" / "30"
        old.mkdir(parents=True)
        new.mkdir(parents=True)
        for i in range(5):
            p = old / ("rollout-old-%d.jsonl" % i)
            p.write_text("")
            os.utime(p, (1000, 1000))
        newest = new / "rollout-newest.jsonl"
        newest.write_text("")
        with mock.patch.object(codex, "MAX_FILES", 2):
            ids = [s["id"] for s in codex.list_sessions(root=root)]
        self.assertIn("rollout-newest", ids)


# ---------------------------------------------------------------- ticket text
class TicketTextTest(unittest.TestCase):
    def test_rejects_invisible_format_characters(self):
        for bad in ("safe \u202egnp.exe", "zero\u200bwidth", "private\ue000use", "line\u2028sep"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                tickets.new(bad, "p", "routine")

    def test_board_card_carries_column(self):
        t = tickets.new("Ship it", "p", "routine")
        t["status"] = "ready"
        cols = board.build([t])["columns"]
        self.assertEqual(cols["in_review"][0]["column"], "in_review")
        self.assertEqual(board.effective_status(t), "in_review")


# ---------------------------------------------------------------- CLI review gate and flows
class CliGateTest(TempEnv):
    def new_ticket(self, title="Add a search box"):
        self.assertEqual(run_cli("init")[0], 0)
        code, out, err = run_cli("new", title)
        self.assertEqual(code, 0, err)
        return out.strip()

    def ticket(self, tid):
        _, out, _ = run_cli("list", "--json")
        return [t for t in json.loads(out)["tickets"] if t["id"] == tid][0]

    def test_merge_without_review_refused(self):
        tid = self.new_ticket()
        self.assertEqual(run_cli("move", tid, "start", "--by", "claude")[0], 0)
        self.assertEqual(run_cli("move", tid, "request_review", "--sha", "abc123")[0], 0)
        # forge "ready" without a reviewer, as a hand edited file would
        t = self.ticket(tid)
        t.pop("effective_status")
        t["status"] = "ready"
        tickets.save(self.home, t)
        code, _, err = run_cli("move", tid, "merge")
        self.assertEqual(code, 2)
        self.assertIn("merge refused", err)
        self.assertEqual(self.ticket(tid)["status"], "ready")

    def test_approve_requires_by_and_other_family(self):
        tid = self.new_ticket()
        run_cli("move", tid, "start", "--by", "claude")
        run_cli("move", tid, "request_review", "--sha", "abc123")
        code, _, err = run_cli("move", tid, "approve")
        self.assertEqual(code, 2)
        self.assertIn("--by", err)
        code, _, err = run_cli("move", tid, "approve", "--by", "claude-opus", "--sha", "abc123")
        self.assertEqual(code, 2)
        self.assertIn("same model family", err)
        self.assertEqual(self.ticket(tid)["status"], "in_review")
        self.assertEqual(run_cli("move", tid, "approve", "--by", "codex", "--sha", "abc123")[0], 0)
        self.assertEqual(run_cli("move", tid, "merge")[0], 0)
        self.assertEqual(self.ticket(tid)["status"], "done")

    def test_old_review_not_reused_on_new_sha(self):
        tid = self.new_ticket()
        run_cli("move", tid, "start", "--by", "claude")
        run_cli("move", tid, "request_review", "--sha", "aaa111")
        self.assertEqual(run_cli("move", tid, "approve", "--by", "codex", "--sha", "aaa111")[0], 0)
        self.assertEqual(run_cli("move", tid, "request_changes")[0], 0)
        t = self.ticket(tid)
        self.assertEqual((t["reviewed_by"], t["reviewed_sha"]), ("", ""))
        run_cli("move", tid, "request_review", "--sha", "bbb222")
        code, _, _ = run_cli("move", tid, "approve")
        self.assertEqual(code, 2)
        self.assertFalse(review.review_ok(self.ticket(tid))[0])

    def test_new_sha_clears_review(self):
        tid = self.new_ticket()
        t = self.ticket(tid)
        t.pop("effective_status")
        t.update(status="running", built_by="claude", reviewed_by="codex", sha="aaa111", reviewed_sha="aaa111")
        tickets.save(self.home, t)
        run_cli("move", tid, "request_review", "--sha", "bbb222")
        t = self.ticket(tid)
        self.assertEqual((t["sha"], t["reviewed_by"], t["reviewed_sha"]), ("bbb222", "", ""))

    def test_approve_with_other_sha_refused(self):
        tid = self.new_ticket()
        run_cli("move", tid, "start", "--by", "claude")
        run_cli("move", tid, "request_review", "--sha", "aaa111")
        code, _, err = run_cli("move", tid, "approve", "--by", "codex", "--sha", "bbb222")
        self.assertEqual(code, 2)
        self.assertIn("not the commit under review", err)

    def test_start_without_by_uses_suggested_engine(self):
        tid = self.new_ticket()
        engine = self.ticket(tid)["engine"]
        self.assertTrue(engine)
        self.assertEqual(run_cli("move", tid, "start")[0], 0)
        self.assertEqual(self.ticket(tid)["built_by"], engine)

    def test_request_review_requires_sha_and_normalizes_case(self):
        tid = self.new_ticket()
        run_cli("move", tid, "start", "--by", "claude")
        code, _, err = run_cli("move", tid, "request_review")
        self.assertEqual(code, 2)
        self.assertIn("--sha", err)
        self.assertEqual(run_cli("move", tid, "request_review", "--sha", "ABC123")[0], 0)
        self.assertEqual(self.ticket(tid)["sha"], "abc123")
        self.assertEqual(run_cli("move", tid, "request_changes")[0], 0)
        self.assertEqual(run_cli("move", tid, "request_review", "--sha", "not-hex")[0], 2)

    def test_list_shows_effective_status(self):
        tid = self.new_ticket()
        t = self.ticket(tid)
        t.pop("effective_status")
        t["status"] = "ready"
        tickets.save(self.home, t)
        _, out, _ = run_cli("list")
        line = [ln for ln in out.splitlines() if ln.startswith(tid)][0]
        self.assertIn("in_review", line)
        self.assertEqual(self.ticket(tid)["effective_status"], "in_review")

    def test_bad_titles_give_clean_errors(self):
        run_cli("init")
        for title in ("", "   ", "x" * 201, "tab\there", "rlo \u202eexe"):
            code, out, err = run_cli("new", title)
            self.assertEqual(code, 2, repr(title))
            self.assertNotIn("Traceback", err)
            self.assertTrue(err.startswith("maestro: "), err)

    def test_symlinked_home_gives_clean_error(self):
        real = self.root / "real"
        real.mkdir(mode=0o700)
        self.home.symlink_to(real)
        for argv in (("init",), ("new", "x"), ("move", "x", "start"), ("list",), ("serve", "--port", "0")):
            code, _, err = run_cli(*argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("symlink", err, argv)

    def test_loose_existing_home_refused_and_untouched(self):
        self.home.mkdir(mode=0o755)
        os.chmod(self.home, 0o755)
        (self.home / "other.txt").write_text("user file")
        code, _, err = run_cli("init", "--demo")
        self.assertEqual(code, 2)
        self.assertIn("chmod 700", err)
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o755)
        self.assertFalse((self.home / "config.json").exists())

    def test_init_keeps_broken_config(self):
        run_cli("init")
        broken = '{"adapters": ["codex"], "port": 9100,,}'
        (self.home / "config.json").write_text(broken)
        code, _, err = run_cli("init", "--demo")
        self.assertEqual(code, 2)
        self.assertIn("will not overwrite", err)
        self.assertEqual((self.home / "config.json").read_text(), broken)

    def test_init_demo_keeps_user_choices(self):
        run_cli("init")
        (self.home / "config.json").write_text(json.dumps({"adapters": ["codex"], "port": 9100, "x": 1}))
        self.assertEqual(run_cli("init", "--demo")[0], 0)
        cfg = json.loads((self.home / "config.json").read_text())
        self.assertEqual(cfg["adapters"], ["codex", "demo"])
        self.assertEqual(cfg["port"], 9100)
        self.assertEqual(cfg["x"], 1)

    def test_init_ignores_planted_tmp_symlink(self):
        self.home.mkdir(mode=0o700)
        os.chmod(self.home, 0o700)
        victim = self.root / "victim.txt"
        victim.write_text("keep")
        (self.home / "config.json.tmp").symlink_to(victim)
        self.assertEqual(run_cli("init", "--demo")[0], 0)
        self.assertEqual(victim.read_text(), "keep")
        self.assertFalse((self.home / "config.json").is_symlink())

    def test_demo_policy_title_not_critical(self):
        from maestro import router

        for spec in cli.DEMO_TICKETS:
            self.assertNotIn("policy", spec["title"].lower())
        self.assertNotEqual(router.suggest("Decide cache eviction policy")["kind"], "critical")
        self.assertEqual(router.suggest("Add RLS policy to the orders table")["kind"], "critical")


# ---------------------------------------------------------------- doctor
class DoctorAgreementTest(TempEnv):
    def checks(self):
        return {c["name"]: c for c in doctor.run()}

    def test_port_outside_accepted_range_fails(self):
        run_cli("init")
        (self.home / "config.json").write_text(json.dumps({"adapters": [], "port": 80}))
        c = self.checks()["config"]
        self.assertEqual(c["status"], "fail")
        self.assertIn("8787", c["detail"])

    def test_bool_port_fails(self):
        run_cli("init")
        (self.home / "config.json").write_text(json.dumps({"adapters": [], "port": True}))
        self.assertEqual(self.checks()["config"]["status"], "fail")

    def test_symlinked_config_fails_like_server(self):
        run_cli("init")
        outside = self.root / "outside.json"
        outside.write_text(json.dumps({"adapters": ["demo"], "port": 9999}))
        (self.home / "config.json").unlink()
        (self.home / "config.json").symlink_to(outside)
        c = self.checks()["config"]
        self.assertEqual(c["status"], "fail")
        self.assertNotIn("9999", c["detail"])

    def test_fifo_config_does_not_hang(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("no FIFOs here")
        run_cli("init")
        (self.home / "config.json").unlink()
        os.mkfifo(self.home / "config.json")
        self.assertEqual(self.checks()["config"]["status"], "fail")

    def test_router_label_uses_fallback(self):
        c = self.checks()["router"]
        self.assertIn("fallback example (routine)", c["detail"])


if __name__ == "__main__":
    unittest.main()
