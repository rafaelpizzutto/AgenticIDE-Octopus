import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from maestro import router
from maestro.adapters import AdapterError, run_fixed


class Hardening(unittest.TestCase):
    def test_child_that_closes_stdout_still_times_out(self):
        code = "import os, time; os.close(1); time.sleep(30)"
        start = time.monotonic()
        with self.assertRaises(AdapterError) as ctx:
            run_fixed([sys.executable, "-c", code], timeout=1)
        self.assertIn("timed out", str(ctx.exception))
        self.assertLess(time.monotonic() - start, 10)

    def test_routing_override_in_a_shared_folder_is_not_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "h"
            home.mkdir(mode=0o700)
            (home / "routing.json").write_text("{}")
            os.chmod(home, 0o775)
            table, source, problems = router.load_table(home)
            self.assertEqual(source, "builtin")
            self.assertIn("mode", " ".join(problems))


if __name__ == "__main__":
    unittest.main()
