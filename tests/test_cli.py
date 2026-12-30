"""Tests for maestro.cli and maestro.doctor. Synthetic data only."""

import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from maestro import VERSION, cli, doctor


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "mhome"
        self.env = mock.patch.dict(os.environ, {"MAESTRO_HOME": str(self.home)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_version(self):
        code, out, _ = run_cli("--version")
        self.assertEqual(code, 0)
        self.assertIn(VERSION, out)

    def test_no_command_prints_help(self):
        code, out, _ = run_cli()
        self.assertEqual(code, 1)
        self.assertIn("usage", out)

    def test_init_creates_private_home(self):
        code, _, _ = run_cli("init")
        self.assertEqual(code, 0)
        self.assertTrue(self.home.is_dir())
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o700)

    def test_init_demo_enables_adapter_and_tickets(self):
        code, _, _ = run_cli("init", "--demo")
        self.assertEqual(code, 0)
        cfg = json.loads((self.home / "config.json").read_text())
        self.assertIn("demo", cfg["adapters"])
        code, out, _ = run_cli("list", "--json")
        data = json.loads(out)
        self.assertEqual(len(data["tickets"]), len(cli.DEMO_TICKETS))
        self.assertEqual(data["problems"], [])
        # idempotent
        run_cli("init", "--demo")
        _, out, _ = run_cli("list", "--json")
        self.assertEqual(len(json.loads(out)["tickets"]), len(cli.DEMO_TICKETS))

    def test_new_and_list(self):
        run_cli("init")
        code, out, _ = run_cli("new", "Add a search box", "--project", "demo-app")
        self.assertEqual(code, 0)
        tid = out.strip()
        self.assertRegex(tid, r"^[a-z0-9-]{1,64}$")
        _, out, _ = run_cli("list", "--json")
        tickets = json.loads(out)["tickets"]
        self.assertEqual([t["id"] for t in tickets], [tid])
        self.assertEqual(tickets[0]["project"], "demo-app")
        self.assertEqual(tickets[0]["status"], "requested")

    def test_move_flow(self):
        run_cli("init")
        _, out, _ = run_cli("new", "Add a search box")
        tid = out.strip()
        self.assertEqual(run_cli("move", tid, "start", "--by", "claude")[0], 0)
        self.assertEqual(run_cli("move", tid, "request_review", "--sha", "abc123")[0], 0)
        self.assertEqual(run_cli("move", tid, "approve", "--by", "codex", "--sha", "abc123")[0], 0)
        _, out, _ = run_cli("list", "--json")
        t = json.loads(out)["tickets"][0]
        self.assertEqual(t["status"], "ready")
        self.assertEqual(t["built_by"], "claude")
        self.assertEqual(t["reviewed_by"], "codex")
        self.assertEqual(t["reviewed_sha"], "abc123")

    def test_move_invalid_transition(self):
        run_cli("init")
        _, out, _ = run_cli("new", "Add a search box")
        code, _, err = run_cli("move", out.strip(), "merge")
        self.assertEqual(code, 2)
        self.assertTrue(err)

    def test_move_unknown_ticket(self):
        run_cli("init")
        code, _, _ = run_cli("move", "no-such-ticket", "start")
        self.assertEqual(code, 1)

    def test_move_unknown_event_rejected(self):
        run_cli("init")
        code, _, _ = run_cli("move", "x", "deploy")
        self.assertEqual(code, 2)

    def test_suggest_is_json(self):
        code, out, _ = run_cli("suggest", "Fix typo in readme")
        self.assertEqual(code, 0)
        data = json.loads(out)
        for key in ("kind", "engine", "reviewer", "reason"):
            self.assertIn(key, data)

    def test_serve_rejects_bad_port(self):
        code, _, _ = run_cli("serve", "--port", "70000")
        self.assertEqual(code, 2)

    def test_list_without_home(self):
        code, _, err = run_cli("list")
        self.assertEqual(code, 1)
        self.assertIn("init", err)


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "mhome"
        self.env = mock.patch.dict(os.environ, {"MAESTRO_HOME": str(self.home)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def by_name(self):
        return {c["name"]: c for c in doctor.run()}

    def test_missing_home_is_warning(self):
        checks = self.by_name()
        self.assertEqual(checks["home"]["status"], "warn")
        self.assertEqual(checks["python"]["status"], "ok")

    def test_clean_demo_install_passes(self):
        run_cli("init", "--demo")
        out = io.StringIO()
        with redirect_stdout(out):
            code = doctor.main(as_json=True)
        data = json.loads(out.getvalue())
        self.assertEqual(code, 0, data)
        self.assertTrue(data["ok"])

    def test_broken_config_fails(self):
        run_cli("init")
        (self.home / "config.json").write_text("{not json")
        self.assertEqual(self.by_name()["config"]["status"], "fail")

    def test_bad_port_fails(self):
        run_cli("init")
        (self.home / "config.json").write_text(json.dumps({"adapters": [], "port": 0}))
        self.assertEqual(self.by_name()["config"]["status"], "fail")

    def test_loose_permissions_warn(self):
        run_cli("init")
        self.home.chmod(0o755)
        self.assertEqual(self.by_name()["home"]["status"], "warn")

    def test_text_output(self):
        run_cli("init", "--demo")
        out = io.StringIO()
        with redirect_stdout(out):
            doctor.main()
        self.assertIn("doctor:", out.getvalue())


if __name__ == "__main__":
    unittest.main()
