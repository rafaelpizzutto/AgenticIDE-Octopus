"""Tests for adapters and session aggregation. No real CLI is ever called."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from maestro import adapters, sessions
from maestro.adapters import AdapterError, claude_code, codex, demo, run_fixed

PY = sys.executable


class RunFixedTests(unittest.TestCase):
    def test_returns_stdout(self):
        out = run_fixed([PY, "-I", "-c", "print('hello')"], timeout=10)
        self.assertEqual(out.strip(), b"hello")

    def test_rejects_bad_argv(self):
        for bad in ("echo hi", [], [1, 2], None):
            with self.assertRaises(AdapterError):
                run_fixed(bad)

    def test_missing_program(self):
        with self.assertRaises(AdapterError):
            run_fixed(["no-such-program-maestro-test-xyz"])

    def test_timeout(self):
        start = time.monotonic()
        with self.assertRaises(AdapterError) as ctx:
            run_fixed([PY, "-I", "-c", "import time; time.sleep(30)"], timeout=0.5)
        self.assertIn("timed out", str(ctx.exception))
        self.assertLess(time.monotonic() - start, 10)

    def test_output_cap(self):
        code = "import sys; sys.stdout.write('x' * 500000)"
        with self.assertRaises(AdapterError) as ctx:
            run_fixed([PY, "-I", "-c", code], timeout=10, max_bytes=1000)
        self.assertIn("exceeded", str(ctx.exception))

    def test_nonzero_exit(self):
        with self.assertRaises(AdapterError):
            run_fixed([PY, "-I", "-c", "raise SystemExit(3)"], timeout=10)

    def test_no_shell_expansion(self):
        out = run_fixed([PY, "-I", "-c", "import sys; print(sys.argv[1])", "$HOME;ls"], timeout=10)
        self.assertEqual(out.strip(), b"$HOME;ls")


class DemoTests(unittest.TestCase):
    def test_demo_sessions(self):
        items = demo.list_sessions()
        self.assertEqual(demo.NAME, "demo")
        self.assertGreaterEqual(len(items), 3)
        for s in items:
            self.assertIn(s["state"], sessions.STATES)
            self.assertTrue(s["updated_at"].endswith("Z"))


class ClaudeCodeTests(unittest.TestCase):
    def test_argv_is_fixed(self):
        self.assertEqual(claude_code.ARGV, ("claude", "agents", "--json", "--all"))

    def test_list_uses_run_fixed_with_limits(self):
        fake = b'[{"id": "a1", "name": "Task one", "status": "running", "cwd": "/tmp/x/sample-app"}]'
        with mock.patch.object(claude_code, "run_fixed", return_value=fake) as m:
            items = claude_code.list_sessions()
        args, kwargs = m.call_args
        self.assertEqual(args[0], ["claude", "agents", "--json", "--all"])
        self.assertIn("timeout", kwargs)
        self.assertIn("max_bytes", kwargs)
        self.assertEqual(items[0]["id"], "a1")
        self.assertEqual(items[0]["engine"], "claude_code")

    def test_parse_dict_shape(self):
        raw = '{"agents": [{"sessionId": "s2", "title": "T", "state": "idle"}, "junk", {"x": 1}]}'
        items = claude_code.parse(raw)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "s2")
        self.assertEqual(items[0]["name"], "T")

    def test_parse_invalid(self):
        for raw in (b"not json", b'{"nothing": 1}', b'"text"'):
            with self.assertRaises(AdapterError):
                claude_code.parse(raw)

    def test_failure_propagates(self):
        with mock.patch.object(claude_code, "run_fixed", side_effect=AdapterError("boom")):
            with self.assertRaises(AdapterError):
                claude_code.list_sessions()


class CodexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "sessions"
        (self.root / "2026" / "01" / "02").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_dir_is_empty(self):
        self.assertEqual(codex.list_sessions(root=Path(self.tmp.name) / "nope"), [])

    def test_reads_names_and_mtimes_only(self):
        now = time.time()
        f1 = self.root / "2026" / "01" / "02" / "rollout-aaa.jsonl"
        f2 = self.root / "2026" / "01" / "02" / "rollout-bbb.jsonl"
        f1.write_text("SECRET CONTENT")
        f2.write_text("SECRET CONTENT")
        (self.root / "notes.txt").write_text("ignored")
        os.utime(f1, (now - 30, now - 30))
        os.utime(f2, (now - 7200, now - 7200))
        real_open = open

        def guarded_open(path, *a, **k):
            if str(path).endswith(".jsonl"):
                raise AssertionError("session file was opened")
            return real_open(path, *a, **k)

        with mock.patch("builtins.open", guarded_open):
            items = codex.list_sessions(root=self.root, now=now)
        self.assertEqual([s["id"] for s in items], ["rollout-aaa", "rollout-bbb"])
        self.assertEqual(items[0]["state"], "working")
        self.assertEqual(items[1]["state"], "stopped")
        for s in items:
            self.assertNotIn("SECRET", repr(s))

    def test_symlinks_not_followed(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "rollout-evil.jsonl").write_text("x")
        try:
            os.symlink(outside, self.root / "link")
            os.symlink(outside / "rollout-evil.jsonl", self.root / "rollout-link.jsonl")
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(codex.list_sessions(root=self.root), [])

    def test_root_symlink_refused(self):
        link = Path(self.tmp.name) / "linked"
        try:
            os.symlink(self.root, link)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(AdapterError):
            codex.list_sessions(root=link)

    def test_codex_home_env(self):
        with mock.patch.dict(os.environ, {"CODEX_HOME": "/nonexistent/sample-codex"}):
            self.assertEqual(codex.sessions_dir(), Path("/nonexistent/sample-codex/sessions"))


class FakeOk:
    NAME = "fake"

    @staticmethod
    def list_sessions():
        return [
            {"id": "f1", "name": "Line\x1b[31m one", "state": "Running", "cwd_name": "/a/b/sample-repo/"},
            {"id": "", "name": "dropped"},
            "junk",
            {"id": "f2", "state": "weird", "cwd_name": "C:\\work\\sample-two", "extra": "dropped"},
        ]


class FakeBad:
    NAME = "bad"

    @staticmethod
    def list_sessions():
        raise RuntimeError("cannot list")


class SessionsTests(unittest.TestCase):
    def test_off_by_default(self):
        self.assertEqual(sessions.list_sessions({}), ([], []))
        self.assertEqual(sessions.list_sessions({"adapters": []}), ([], []))

    def test_demo_enabled(self):
        items, problems = sessions.list_sessions({"adapters": ["demo"]})
        self.assertEqual(problems, [])
        self.assertTrue(items)

    def test_unknown_adapter(self):
        items, problems = sessions.list_sessions({"adapters": ["nope"]})
        self.assertEqual(items, [])
        self.assertIn("unknown adapter", problems[0])

    def test_normalizes_and_isolates_failures(self):
        reg = {"fake": FakeOk, "bad": FakeBad}
        items, problems = sessions.list_sessions({"adapters": ["fake", "bad", "fake"]}, registry=reg)
        self.assertEqual(len(problems), 1)
        self.assertIn("bad", problems[0])
        self.assertEqual([s["id"] for s in items], ["f1", "f2"])
        first, second = items
        self.assertEqual(set(first), {"id", "engine", "name", "state", "cwd_name", "updated_at"})
        self.assertEqual(first["state"], "working")
        self.assertEqual(first["cwd_name"], "sample-repo")
        self.assertNotIn("\x1b", first["name"])
        self.assertEqual(first["engine"], "fake")
        self.assertIsNone(first["updated_at"])
        self.assertEqual(second["state"], "unknown")
        self.assertEqual(second["cwd_name"], "sample-two")
        self.assertEqual(second["name"], "f2")

    def test_claude_adapter_failure_is_problem(self):
        with mock.patch.object(claude_code, "run_fixed", side_effect=AdapterError("program not found: claude")):
            items, problems = sessions.list_sessions({"adapters": ["claude_code"]})
        self.assertEqual(items, [])
        self.assertIn("program not found", problems[0])

    def test_package_exports(self):
        self.assertTrue(callable(adapters.run_fixed))


if __name__ == "__main__":
    unittest.main()
