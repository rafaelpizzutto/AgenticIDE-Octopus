"""Tests for maestro.home, maestro.tickets and maestro.board, including hostile input."""

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import maestro  # noqa: E402
from maestro import board, home, tickets  # noqa: E402


def make_ticket(tid="fix-login-form", **over):
    t = {
        "id": tid,
        "title": "Fix the login form",
        "project": "demo-shop",
        "kind": "routine code",
        "status": "requested",
        "engine": "engine-a",
        "reviewer": "engine-b",
        "built_by": "",
        "reviewed_by": "",
        "sha": "",
        "reviewed_sha": "",
        "depends_on": [],
        "created_at": "2026-01-02T03:04:05Z",
        "updated_at": "2026-01-02T03:04:05Z",
        "note": "",
    }
    t.update(over)
    return t


class TempHome(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self._env = mock.patch.dict(os.environ, {"MAESTRO_HOME": str(self.home)})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def tdir(self):
        self.home.mkdir(mode=0o700, exist_ok=True)
        os.chmod(self.home, 0o700)
        d = self.home / "tickets"
        d.mkdir(mode=0o700, exist_ok=True)
        os.chmod(d, 0o700)
        return d

    def write_raw(self, name, content):
        p = self.tdir() / name
        if isinstance(content, str):
            content = content.encode("utf-8")
        p.write_bytes(content)
        return p


class TestVersion(unittest.TestCase):
    def test_version(self):
        self.assertEqual(maestro.VERSION, "0.1.0")


class TestHome(TempHome):
    def test_home_dir_honors_env(self):
        self.assertEqual(home.home_dir(), self.home.absolute())

    def test_home_dir_default(self):
        with mock.patch.dict(os.environ, {"MAESTRO_HOME": ""}):
            self.assertEqual(home.home_dir(), Path.home() / ".local" / "share" / "agenticide-octopus")

    def test_ensure_home_creates_0700(self):
        p = home.ensure_home()
        self.assertEqual(p, self.home.absolute())
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((p / "tickets").stat().st_mode), 0o700)

    def test_ensure_home_refuses_loose_existing_dir_without_chmod(self):
        self.home.mkdir(mode=0o755)
        os.chmod(self.home, 0o755)
        with self.assertRaises(ValueError) as ctx:
            home.ensure_home()
        self.assertIn("chmod 700", str(ctx.exception))
        # an existing directory is never changed behind the user's back
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o755)

    def test_ensure_home_accepts_existing_private_dir(self):
        self.home.mkdir(mode=0o700)
        os.chmod(self.home, 0o700)
        self.assertEqual(home.ensure_home(), self.home.absolute())

    def test_ensure_home_refuses_dir_owned_by_someone_else(self):
        self.home.mkdir(mode=0o700)
        with mock.patch.object(os, "getuid", return_value=os.getuid() + 12345):
            with self.assertRaises(ValueError) as ctx:
                home.ensure_home()
        self.assertIn("another user", str(ctx.exception))

    def test_write_config_ignores_planted_tmp_symlink(self):
        home.ensure_home()
        victim = self.root / "victim.txt"
        victim.write_text("keep me")
        (self.home / "config.json.tmp").symlink_to(victim)
        home.write_config(self.home, {"adapters": [], "port": 8787})
        self.assertEqual(victim.read_text(), "keep me")
        cfg = self.home / "config.json"
        self.assertFalse(cfg.is_symlink())
        self.assertEqual(stat.S_IMODE(cfg.stat().st_mode), 0o600)
        self.assertEqual(json.loads(cfg.read_text())["port"], 8787)

    def test_write_config_refuses_symlinked_config(self):
        home.ensure_home()
        victim = self.root / "victim.json"
        victim.write_text("{}")
        (self.home / "config.json").symlink_to(victim)
        with self.assertRaises(ValueError):
            home.write_config(self.home, {"adapters": []})
        self.assertEqual(victim.read_text(), "{}")

    def test_path_is_indirect(self):
        real = self.root / "real"
        real.mkdir()
        link = self.root / "link"
        link.symlink_to(real)
        self.assertTrue(home.path_is_indirect(link / "home"))
        self.assertFalse(home.path_is_indirect(real.resolve() / "home"))

    def test_ensure_home_refuses_symlink(self):
        real = self.root / "real"
        real.mkdir()
        self.home.symlink_to(real)
        with self.assertRaises(ValueError):
            home.ensure_home()

    def test_ensure_home_refuses_file(self):
        self.home.write_text("x")
        with self.assertRaises(ValueError):
            home.ensure_home()

    def test_config_missing_gives_defaults(self):
        self.assertEqual(home.config(), {"adapters": [], "port": 8787})

    def test_config_valid(self):
        home.ensure_home()
        (self.home / "config.json").write_text(json.dumps({"adapters": ["demo", "codex"], "port": 9000}))
        self.assertEqual(home.config(), {"adapters": ["demo", "codex"], "port": 9000})
        self.assertEqual(home.config(self.home)["port"], 9000)

    def test_config_broken_variants(self):
        home.ensure_home()
        cfg = self.home / "config.json"
        bad = [
            b"{not json",
            b"[1, 2]",
            b"null",
            b"\xff\xfe garbage",
            b'{"port": NaN}',
            b"[" * 100000,
        ]
        for content in bad:
            cfg.write_bytes(content)
            self.assertEqual(home.config(), {"adapters": [], "port": 8787}, content[:20])

    def test_config_bad_fields_fall_back_individually(self):
        home.ensure_home()
        cfg = self.home / "config.json"
        cases = [
            ({"port": True}, 8787),
            ({"port": "9000"}, 8787),
            ({"port": 80}, 8787),
            ({"port": 70000}, 8787),
            ({"port": 9001.5}, 8787),
        ]
        for data, port in cases:
            cfg.write_text(json.dumps(data))
            self.assertEqual(home.config()["port"], port, data)
        cfg.write_text(json.dumps({"adapters": ["demo", "../evil", 3, "Demo", "demo", "x" * 40], "port": 9002}))
        self.assertEqual(home.config(), {"adapters": ["demo"], "port": 9002})
        cfg.write_text(json.dumps({"adapters": "demo"}))
        self.assertEqual(home.config()["adapters"], [])

    def test_config_symlink_refused(self):
        home.ensure_home()
        secret = self.root / "other.json"
        secret.write_text(json.dumps({"adapters": ["demo"], "port": 9100}))
        (self.home / "config.json").symlink_to(secret)
        self.assertEqual(home.config(), {"adapters": [], "port": 8787})

    def test_config_huge_refused(self):
        home.ensure_home()
        (self.home / "config.json").write_text('{"port": 9000, "pad": "' + "a" * (home.MAX_CONFIG_BYTES + 10) + '"}')
        self.assertEqual(home.config()["port"], 8787)

    def test_config_fifo_does_not_hang(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("no mkfifo")
        home.ensure_home()
        os.mkfifo(self.home / "config.json")
        self.assertEqual(home.config(), {"adapters": [], "port": 8787})

    def test_config_directory_refused(self):
        home.ensure_home()
        (self.home / "config.json").mkdir()
        self.assertEqual(home.config()["port"], 8787)

    def test_read_small_file(self):
        p = self.root / "f.txt"
        p.write_bytes(b"abc")
        self.assertEqual(home.read_small_file(p, 3), b"abc")
        with self.assertRaises(ValueError):
            home.read_small_file(p, 2)
        with self.assertRaises(FileNotFoundError):
            home.read_small_file(self.root / "missing", 10)


class TestTicketValidation(unittest.TestCase):
    def test_valid_roundtrip(self):
        t = tickets.validate(make_ticket())
        self.assertEqual(list(t), list(tickets.FIELDS))

    def test_new(self):
        t = tickets.new("Add CSV export to Reports!", "demo-shop", "routine code")
        self.assertTrue(tickets.valid_id(t["id"]))
        self.assertTrue(t["id"].startswith("add-csv-export-to-reports-"))
        self.assertEqual(t["status"], "requested")
        self.assertEqual(t["depends_on"], [])
        self.assertTrue(t["created_at"].endswith("Z"))
        self.assertNotEqual(tickets.new("Same", "", "")["id"], tickets.new("Same", "", "")["id"])

    def test_new_odd_titles(self):
        for title in ("!!!", "Café au lait", "x" * 200, "日本"):
            t = tickets.new(title, "", "")
            self.assertTrue(tickets.valid_id(t["id"]), t["id"])
            self.assertLessEqual(len(t["id"]), 64)
        with self.assertRaises(ValueError):
            tickets.new("   ", "", "")
        with self.assertRaises(ValueError):
            tickets.new("x" * 201, "", "")

    def test_bad_ids(self):
        bad = ["", "A", "a_b", "../etc", "a/b", "a.b", "a b", "abc\n", "\nabc", "a" * 65,
               "١٢", "ａ", None, 5, ["a"], "a\x00b"]
        for tid in bad:
            with self.assertRaises(ValueError, msg=repr(tid)):
                tickets.validate(make_ticket(tid))
        for tid in bad:
            if isinstance(tid, str) or tid is None:
                with self.assertRaises(ValueError):
                    tickets.ticket_path(Path("/nonexistent"), tid)
        self.assertTrue(tickets.valid_id("a" * 64))
        self.assertTrue(tickets.valid_id("0-0"))

    def test_bad_fields(self):
        cases = [
            {"status": "merged"},
            {"status": None},
            {"title": ""},
            {"title": 5},
            {"title": "line\nbreak"},
            {"title": "bell\x07"},
            {"title": "sep\u2028x"},
            {"project": "p" * 65},
            {"engine": True},
            {"note": "n" * 4001},
            {"sha": "XYZ"},
            {"sha": "A" * 40},
            {"reviewed_sha": "a" * 65},
            {"sha": 123},
            {"depends_on": "other"},
            {"depends_on": ["fix-login-form"]},
            {"depends_on": ["../x"]},
            {"depends_on": [f"d{i}" for i in range(51)]},
            {"created_at": "yesterday"},
            {"created_at": "2026-01-02T03:04:05"},
            {"created_at": "2026-01-02T03:04:05+02:00"},
            {"created_at": None},
            {"updated_at": 12},
        ]
        for over in cases:
            with self.assertRaises(ValueError, msg=repr(over)):
                tickets.validate(make_ticket(**over))
        with self.assertRaises(ValueError):
            tickets.validate(["not", "a", "dict"])

    def test_normalization(self):
        t = tickets.validate(make_ticket(note="multi\nline\ttab", depends_on=["a", "a", "b"],
                                         extra="dropped", engine=None, updated_at=None))
        self.assertEqual(t["note"], "multi\nline\ttab")
        self.assertEqual(t["depends_on"], ["a", "b"])
        self.assertNotIn("extra", t)
        self.assertEqual(t["engine"], "")
        self.assertEqual(t["updated_at"], t["created_at"])
        self.assertEqual(tickets.validate(make_ticket(created_at="2026-01-02T03:04:05+00:00"))["status"], "requested")


class TestTicketStorage(TempHome):
    def test_load_missing_dir(self):
        self.assertEqual(tickets.load_all(self.home), ([], []))

    def test_save_and_load(self):
        p = tickets.save(self.home, make_ticket(), touch=False)
        self.assertEqual(p, self.home / "tickets" / "fix-login-form.json")
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.home.stat().st_mode), 0o700)
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual(problems, [])
        self.assertEqual(loaded, [tickets.validate(make_ticket())])
        self.assertEqual([n for n in os.listdir(p.parent) if n.startswith(".tmp")], [])

    def test_save_touch_updates_timestamp(self):
        tickets.save(self.home, make_ticket())
        loaded, _ = tickets.load_all(self.home)
        self.assertNotEqual(loaded[0]["updated_at"], "2026-01-02T03:04:05Z")
        self.assertEqual(loaded[0]["created_at"], "2026-01-02T03:04:05Z")

    def test_save_does_not_mutate_input(self):
        t = make_ticket()
        tickets.save(self.home, t)
        self.assertEqual(t["updated_at"], "2026-01-02T03:04:05Z")

    def test_save_overwrite(self):
        tickets.save(self.home, make_ticket())
        tickets.save(self.home, make_ticket(status="running"))
        loaded, _ = tickets.load_all(self.home)
        self.assertEqual([t["status"] for t in loaded], ["running"])

    def test_save_rejects_invalid_and_writes_nothing(self):
        for t in (make_ticket("../escape"), make_ticket(status="bogus"), "not a dict", make_ticket("a/b")):
            with self.assertRaises(ValueError):
                tickets.save(self.home, t)
        self.assertFalse((self.root / "escape.json").exists())
        d = self.home / "tickets"
        self.assertEqual(os.listdir(d) if d.exists() else [], [])

    def test_save_refuses_symlinked_tickets_dir(self):
        self.home.mkdir(mode=0o700)
        outside = self.root / "outside"
        outside.mkdir()
        (self.home / "tickets").symlink_to(outside)
        with self.assertRaises(ValueError):
            tickets.save(self.home, make_ticket())
        self.assertEqual(os.listdir(outside), [])

    def test_save_replaces_symlink_not_target(self):
        victim = self.root / "victim.txt"
        victim.write_text("untouched")
        (self.tdir() / "fix-login-form.json").symlink_to(victim)
        tickets.save(self.home, make_ticket())
        self.assertEqual(victim.read_text(), "untouched")
        p = self.home / "tickets" / "fix-login-form.json"
        self.assertFalse(p.is_symlink())

    def test_save_failure_cleans_temp(self):
        with mock.patch("maestro.tickets.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                tickets.save(self.home, make_ticket())
        self.assertEqual(os.listdir(self.home / "tickets"), [])

    def test_load_sorted(self):
        tickets.save(self.home, make_ticket("b-two", created_at="2026-01-03T00:00:00Z"), touch=False)
        tickets.save(self.home, make_ticket("a-one", created_at="2026-01-03T00:00:00Z"), touch=False)
        tickets.save(self.home, make_ticket("c-zero", created_at="2026-01-01T00:00:00Z"), touch=False)
        loaded, _ = tickets.load_all(self.home)
        self.assertEqual([t["id"] for t in loaded], ["c-zero", "a-one", "b-two"])

    def test_load_skips_symlinked_ticket(self):
        outside = self.root / "outside.json"
        outside.write_text(json.dumps(make_ticket("leak")))
        (self.tdir() / "leak.json").symlink_to(outside)
        tickets.save(self.home, make_ticket(), touch=False)
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual([t["id"] for t in loaded], ["fix-login-form"])
        self.assertEqual(len(problems), 1)
        self.assertIn("leak.json", problems[0])
        self.assertIn("symlink", problems[0])

    def test_load_dangling_symlink(self):
        (self.tdir() / "gone.json").symlink_to(self.root / "nowhere.json")
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual(loaded, [])
        self.assertEqual(len(problems), 1)

    def test_load_refuses_symlinked_tickets_dir(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "x.json").write_text(json.dumps(make_ticket("x")))
        self.home.mkdir(mode=0o700)
        (self.home / "tickets").symlink_to(outside)
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual(loaded, [])
        self.assertEqual(len(problems), 1)

    def test_load_tickets_path_is_file(self):
        self.home.mkdir(mode=0o700)
        (self.home / "tickets").write_text("x")
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual(loaded, [])
        self.assertEqual(len(problems), 1)

    def test_load_huge_file(self):
        t = make_ticket("huge", note="")
        body = json.dumps(t)[:-1] + ', "pad": "' + "a" * (tickets.MAX_TICKET_BYTES + 1) + '"}'
        self.write_raw("huge.json", body)
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual(loaded, [])
        self.assertIn("too large", problems[0])

    def test_load_sparse_huge_file(self):
        p = self.tdir() / "sparse.json"
        with open(p, "wb") as fh:
            fh.truncate(10 * 1024 * 1024 * 1024)
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual(loaded, [])
        self.assertIn("too large", problems[0])

    def test_load_bad_file_names(self):
        self.write_raw("UPPER.json", json.dumps(make_ticket("upper")))
        self.write_raw("has space.json", json.dumps(make_ticket("x")))
        self.write_raw("a_b.json", json.dumps(make_ticket("x")))
        self.write_raw(("a" * 65) + ".json", json.dumps(make_ticket("x")))
        self.write_raw("bad\nname.json", json.dumps(make_ticket("x")))
        self.write_raw("notes.txt", "ignored silently")
        self.write_raw(".tmp-abc.json", "{partial")
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual(loaded, [])
        self.assertEqual(len(problems), 5)
        for p in problems:
            self.assertNotIn("\n", p)

    def test_load_id_mismatch(self):
        self.write_raw("one.json", json.dumps(make_ticket("two")))
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual(loaded, [])
        self.assertIn("does not match", problems[0])

    def test_load_bad_contents(self):
        contents = {
            "a1.json": "{broken",
            "a2.json": "[]",
            "a3.json": "null",
            "a4.json": b"\xff\xfe\x00",
            "a5.json": json.dumps(make_ticket("a5"))[:-1] + ', "x": NaN}',
            "a6.json": "[" * 200000,
            "a7.json": json.dumps(make_ticket("a7", status="hacked")),
            "a8.json": "",
            "a9.json": json.dumps(make_ticket("a9", title="<script>alert(1)</script>")),
        }
        for name, body in contents.items():
            self.write_raw(name, body)
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual([t["id"] for t in loaded], ["a9"])
        self.assertEqual(loaded[0]["title"], "<script>alert(1)</script>")
        self.assertEqual(len(problems), 8)

    def test_load_fifo_and_directory(self):
        if hasattr(os, "mkfifo"):
            os.mkfifo(self.tdir() / "pipe.json")
        (self.tdir() / "dir.json").mkdir()
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual(loaded, [])
        self.assertEqual(len(problems), 2 if hasattr(os, "mkfifo") else 1)

    def test_load_unreadable_file(self):
        if os.geteuid() == 0:
            self.skipTest("root ignores permissions")
        p = self.write_raw("locked.json", json.dumps(make_ticket("locked")))
        os.chmod(p, 0)
        loaded, problems = tickets.load_all(self.home)
        self.assertEqual(loaded, [])
        self.assertEqual(len(problems), 1)

    def test_load_ticket_cap(self):
        with mock.patch.object(tickets, "MAX_TICKETS", 3):
            for i in range(5):
                tickets.save(self.home, make_ticket(f"t{i}"), touch=False)
            loaded, problems = tickets.load_all(self.home)
        self.assertEqual(len(loaded), 3)
        self.assertEqual(len(problems), 1)


def ok_review(ticket):
    return (bool(ticket.get("reviewed_sha")) and ticket.get("reviewed_sha") == ticket.get("sha"), "stub")


class TestBoard(unittest.TestCase):
    def test_columns(self):
        self.assertEqual(board.COLUMNS, ("requested", "running", "needs_you", "in_review", "ready", "done"))

    def test_shape_and_placement(self):
        ts = [make_ticket(f"t-{s}".replace("_", "-"), status=s) for s in board.COLUMNS]
        with mock.patch.object(board, "_review_ok", side_effect=lambda t: (True, "ok")):
            out = board.build(ts, [])
        self.assertEqual(set(out), {"columns", "problems", "generated_at"})
        self.assertEqual(list(out["columns"]), list(board.COLUMNS))
        for s in board.COLUMNS:
            self.assertEqual(len(out["columns"][s]), 1, s)
        self.assertEqual(out["problems"], [])
        self.assertTrue(out["generated_at"].endswith("Z"))

    def test_ready_requires_review(self):
        ready_ok = make_ticket("ok", status="ready", sha="abc1", reviewed_sha="abc1")
        ready_bad = make_ticket("bad", status="ready", sha="abc1", reviewed_sha="abc0")
        with mock.patch.object(board, "_review_ok", side_effect=ok_review):
            out = board.build([ready_ok, ready_bad], [])
        self.assertEqual([c["id"] for c in out["columns"]["ready"]], ["ok"])
        self.assertEqual([c["id"] for c in out["columns"]["in_review"]], ["bad"])
        self.assertTrue(out["columns"]["ready"][0]["review_ok"])
        self.assertFalse(out["columns"]["in_review"][0]["review_ok"])

    def test_review_failure_fails_closed(self):
        t = make_ticket("x", status="ready")
        fake = mock.Mock()
        fake.review_ok.side_effect = RuntimeError("boom")
        with mock.patch.dict(sys.modules, {"maestro.review": fake}):
            with mock.patch.object(maestro, "review", fake, create=True):
                out = board.build([t], [])
        self.assertEqual([c["id"] for c in out["columns"]["in_review"]], ["x"])
        self.assertIn("RuntimeError", out["columns"]["in_review"][0]["review_reason"])

    def test_review_module_missing_fails_closed(self):
        t = make_ticket("x", status="ready")
        with mock.patch.dict(sys.modules, {"maestro.review": None}):
            saved = maestro.__dict__.pop("review", None)
            try:
                out = board.build([t], [])
            finally:
                if saved is not None:
                    maestro.review = saved
        self.assertEqual([c["id"] for c in out["columns"]["in_review"]], ["x"])

    def test_blocked_by(self):
        ts = [
            make_ticket("base-done", status="done"),
            make_ticket("base-open", status="running"),
            make_ticket("child", depends_on=["base-done", "base-open", "missing-one"]),
        ]
        with mock.patch.object(board, "_review_ok", return_value=(False, "x")):
            out = board.build(ts, [])
        child = out["columns"]["requested"][0]
        self.assertEqual(child["blocked_by"], ["base-open", "missing-one"])
        self.assertEqual(out["columns"]["done"][0]["blocked_by"], [])

    def test_cards_are_copies(self):
        t = make_ticket("x", depends_on=["y"])
        with mock.patch.object(board, "_review_ok", return_value=(False, "x")):
            out = board.build([t], [])
        card = out["columns"]["requested"][0]
        card["depends_on"].append("z")
        card["title"] = "changed"
        self.assertEqual(t["depends_on"], ["y"])
        self.assertEqual(t["title"], "Fix the login form")
        self.assertNotIn("blocked_by", t)

    def test_hostile_input(self):
        ts = [
            "string",
            None,
            {"id": "../x", "status": "requested"},
            {"id": "dup", "status": "requested", "title": "first"},
            {"id": "dup", "status": "done", "title": "second"},
            {"id": "weird", "status": "exploded"},
            {"id": "deps", "status": "requested", "depends_on": "notalist"},
            {"id": "deps2", "status": "requested", "depends_on": [5, None]},
        ]
        with mock.patch.object(board, "_review_ok", return_value=(False, "x")):
            out = board.build(ts, None)
        ids = [c["id"] for c in out["columns"]["requested"]]
        self.assertEqual(ids, ["dup", "deps", "deps2"])
        self.assertEqual(out["columns"]["requested"][0]["title"], "first")
        self.assertEqual(out["columns"]["requested"][1]["blocked_by"], [])
        self.assertEqual(out["columns"]["requested"][2]["blocked_by"], ["5", "None"])
        self.assertEqual(len(out["problems"]), 5)

    def test_not_a_list(self):
        out = board.build("nope", "nope")
        self.assertEqual(sum(len(v) for v in out["columns"].values()), 0)
        self.assertEqual(len(out["problems"]), 2)

    def test_empty(self):
        out = board.build([], [])
        self.assertEqual(out["problems"], [])
        self.assertTrue(all(v == [] for v in out["columns"].values()))

    def test_with_real_review_module(self):
        try:
            from maestro import review  # noqa: F401
        except ImportError:
            self.skipTest("maestro.review not available")
        same = make_ticket("same", status="ready", built_by="engine-a", reviewed_by="engine-a",
                           sha="abc", reviewed_sha="abc")
        unreviewed = make_ticket("none", status="ready", sha="abc")
        out = board.build([same, unreviewed], [])
        self.assertEqual(out["columns"]["ready"], [])
        self.assertEqual(len(out["columns"]["in_review"]), 2)

    def test_board_from_loaded_tickets(self):
        with tempfile.TemporaryDirectory() as d:
            h = Path(d) / "h"
            tickets.save(h, make_ticket("a"), touch=False)
            tickets.save(h, make_ticket("b", status="running", depends_on=["a"]), touch=False)
            loaded, problems = tickets.load_all(h)
            out = board.build(loaded, [])
        self.assertEqual(problems, [])
        self.assertEqual(out["columns"]["running"][0]["blocked_by"], ["a"])


if __name__ == "__main__":
    unittest.main()
