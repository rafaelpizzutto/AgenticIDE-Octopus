import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_cli import run_cli
from maestro import doctor, home, tickets


class LateApprovalAndUnsafeHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "h"
        patch = mock.patch.dict(os.environ, {"MAESTRO_HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)
        self.assertEqual(run_cli("init")[0], 0)
        run_cli("new", "Fix a thing")
        self.tid = tickets.load_all(home.home_dir())[0][0]["id"]
        run_cli("move", self.tid, "start", "--by", "claude")
        run_cli("move", self.tid, "request_review", "--sha", "aaa111")

    def test_approve_without_sha_is_refused(self):
        code, _, err = run_cli("move", self.tid, "approve", "--by", "codex")
        self.assertEqual(code, 2)
        self.assertIn("--sha", err)

    def test_merge_with_other_sha_is_refused(self):
        self.assertEqual(run_cli("move", self.tid, "approve", "--by", "codex", "--sha", "aaa111")[0], 0)
        self.assertEqual(run_cli("move", self.tid, "merge", "--sha", "bbb222")[0], 2)

    def test_doctor_does_not_read_an_unsafe_home(self):
        os.chmod(self.home, 0o755)
        names = [c["name"] for c in doctor.run()]
        self.assertNotIn("sessions", names)
        self.assertNotIn("config", names)


if __name__ == "__main__":
    unittest.main()
