"""Tests for maestro.router and maestro.review (synthetic data only)."""

from __future__ import annotations

import itertools
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from maestro import review, router


def ticket(**kw):
    base = {
        "id": "demo-1",
        "title": "Synthetic ticket",
        "built_by": "claude",
        "reviewed_by": "codex",
        "sha": "abc1234",
        "reviewed_sha": "abc1234",
    }
    base.update(kw)
    return base


class ReviewOkTests(unittest.TestCase):
    def test_valid_review(self):
        ok, reason = review.review_ok(ticket())
        self.assertTrue(ok, reason)

    def test_valid_review_normalizes_case_and_space(self):
        ok, _ = review.review_ok(ticket(built_by=" Claude ", reviewed_by="GPT-x", sha="ABC", reviewed_sha="abc "))
        self.assertTrue(ok)

    def test_false_cases(self):
        cases = {
            "not a dict": (["x"], "not an object"),
            "none": (None, "not an object"),
            "reviewer missing": (ticket(reviewed_by=None), "reviewed_by is empty"),
            "reviewer key absent": ({k: v for k, v in ticket().items() if k != "reviewed_by"}, "reviewed_by is empty"),
            "reviewer blank": (ticket(reviewed_by="   "), "reviewed_by is empty"),
            "reviewer not a string": (ticket(reviewed_by=42), "reviewed_by is empty"),
            "builder missing": (ticket(built_by=""), "built_by is empty"),
            "builder not a string": (ticket(built_by=["claude"]), "built_by is empty"),
            "same engine": (ticket(built_by="codex", reviewed_by="codex"), "same engine"),
            "same engine other case": (ticket(built_by="Codex", reviewed_by="codex "), "same engine"),
            "same family": (ticket(built_by="claude-sonnet", reviewed_by="claude-opus"), "same model family"),
            "same family aliases": (ticket(built_by="codex", reviewed_by="gpt-large"), "same model family"),
            "same unknown family": (ticket(built_by="local-a", reviewed_by="local-b"), "same model family"),
            "sha empty": (ticket(sha=""), "sha is empty"),
            "sha none": (ticket(sha=None), "sha is empty"),
            "reviewed sha empty": (ticket(reviewed_sha=""), "reviewed_sha is empty"),
            "both shas empty": (ticket(sha="", reviewed_sha=""), "sha is empty"),
            "stale review": (ticket(reviewed_sha="def5678"), "stale"),
        }
        for name, (t, expected) in cases.items():
            with self.subTest(name):
                ok, reason = review.review_ok(t)
                self.assertFalse(ok)
                self.assertIn(expected, reason)

    def test_model_family(self):
        self.assertEqual(review.model_family("claude"), "anthropic")
        self.assertEqual(review.model_family("Sonnet-4"), "anthropic")
        self.assertEqual(review.model_family("codex"), "openai")
        self.assertEqual(review.model_family("gemini-pro"), "google")
        self.assertEqual(review.model_family("tests"), "tests")
        self.assertEqual(review.model_family("local-model:7b"), "local")
        self.assertEqual(review.model_family(""), "")
        self.assertEqual(review.model_family(None), "")


class NextStatusTests(unittest.TestCase):
    EXPECTED = {
        ("requested", "start"): "running",
        ("requested", "ask"): "needs_you",
        ("running", "ask"): "needs_you",
        ("running", "request_review"): "in_review",
        ("needs_you", "start"): "running",
        ("in_review", "request_changes"): "running",
        ("in_review", "approve"): "ready",
        ("ready", "request_changes"): "running",
        ("ready", "merge"): "done",
        ("done", "reopen"): "requested",
    }

    def test_statuses_and_events_match_spec(self):
        self.assertEqual(review.STATUSES, ("requested", "running", "needs_you", "in_review", "ready", "done"))
        self.assertEqual(
            set(review.EVENTS),
            {"start", "ask", "request_review", "request_changes", "approve", "merge", "reopen"},
        )
        self.assertEqual(review.TRANSITIONS, self.EXPECTED)

    def test_every_pair(self):
        for status, event in itertools.product(review.STATUSES, review.EVENTS):
            with self.subTest(status=status, event=event):
                if (status, event) in self.EXPECTED:
                    self.assertEqual(review.next_status(status, event), self.EXPECTED[(status, event)])
                else:
                    with self.assertRaises(ValueError):
                        review.next_status(status, event)

    def test_every_status_reachable_and_every_event_used(self):
        reached = {"requested"} | set(self.EXPECTED.values())
        self.assertEqual(reached, set(review.STATUSES))
        self.assertEqual({e for (_, e) in self.EXPECTED}, set(review.EVENTS))

    def test_unknown_status_and_event(self):
        for status, event in [("bogus", "start"), ("running", "bogus"), ("", ""), (None, "start")]:
            with self.subTest(status=status, event=event):
                with self.assertRaises(ValueError):
                    review.next_status(status, event)

    def test_happy_path(self):
        status = "requested"
        for event in ["start", "ask", "start", "request_review", "request_changes",
                      "request_review", "approve", "merge", "reopen"]:
            status = review.next_status(status, event)
        self.assertEqual(status, "requested")


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write_override(self, data):
        path = self.home / "routing.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def test_builtin_rules(self):
        cases = {
            "Fix refund rounding in billing": ("critical", "codex", "claude"),
            "Rotate the API token handling": ("critical", "codex", "claude"),
            "Add migration for orders table": ("critical", "codex", "claude"),
            "Mesh collision for 3D viewer": ("geometry", "claude", "codex"),
            "Architecture for the sync service": ("planning", "claude", "codex"),
            "Update README install steps": ("docs", "claude", "codex"),
            "Rename a button label": ("routine", "claude", "tests"),
        }
        for title, (kind, engine, reviewer) in cases.items():
            with self.subTest(title):
                out = router.suggest(title, home=self.home)
                self.assertEqual((out["kind"], out["engine"], out["reviewer"]), (kind, engine, reviewer))
                self.assertIn("builtin", out["reason"])
                self.assertEqual(set(out), {"kind", "engine", "reviewer", "reason"})

    def test_first_matching_rule_wins(self):
        out = router.suggest("Plan the payment flow", home=self.home)
        self.assertEqual(out["kind"], "critical")

    def test_case_insensitive(self):
        self.assertEqual(router.suggest("SECURITY review", home=self.home)["kind"], "critical")

    def test_fallback_and_odd_titles(self):
        for title in ["", "   ", "Tweak spacing", None, "x" * 100000]:
            with self.subTest(title=str(title)[:20]):
                out = router.suggest(title, home=self.home)
                self.assertEqual(out["kind"], "routine")
                self.assertIn("no rule matched", out["reason"])

    def test_explicit_kind(self):
        out = router.suggest("Rename a button", kind="geometry", home=self.home)
        self.assertEqual(out["kind"], "geometry")
        self.assertIn("given explicitly", out["reason"])

    def test_unknown_kind_falls_back(self):
        out = router.suggest("Fix billing", kind="nonsense", home=self.home)
        self.assertEqual(out["kind"], "routine")
        self.assertIn("not in the table", out["reason"])

    def test_user_override_replaces_table(self):
        self.write_override({
            "fallback": "plain",
            "kinds": {
                "plain": {"engine": "engine-a", "reviewer": "engine-b"},
                "risky": {"engine": "engine-c", "reviewer": "engine-d"},
            },
            "rules": [{"kind": "risky", "pattern": "danger"}],
        })
        self.assertEqual(router.suggest("Danger zone", home=self.home)["engine"], "engine-c")
        out = router.suggest("Fix billing", home=self.home)
        self.assertEqual((out["kind"], out["engine"]), ("plain", "engine-a"))
        self.assertIn("user", out["reason"])

    def test_override_via_env(self):
        self.write_override({"kinds": {"routine": {"engine": "env-a", "reviewer": "env-b"}}})
        with mock.patch.dict(os.environ, {"MAESTRO_HOME": str(self.home)}):
            self.assertEqual(router.suggest("anything")["engine"], "env-a")

    def test_bad_rules_skipped_in_override(self):
        self.write_override({
            "kinds": {"routine": {"engine": "a", "reviewer": "b"}, "x": {"engine": "c", "reviewer": "d"}},
            "rules": [
                {"kind": "x", "pattern": "([unclosed"},
                {"kind": "missing", "pattern": "foo"},
                {"kind": "x", "pattern": ""},
                "not an object",
                {"kind": "x", "pattern": "foo"},
            ],
        })
        out = router.suggest("foo bar", home=self.home)
        self.assertEqual(out["kind"], "x")
        self.assertIn("invalid regex", out["reason"])
        self.assertIn("unknown kind", out["reason"])

    def test_broken_overrides_fall_back_to_builtin(self):
        broken = {
            "not json": "{nope",
            "not an object": "[1, 2]",
            "no kinds": json.dumps({"rules": []}),
            "no fallback kind": json.dumps({"kinds": {"a": {"engine": "x", "reviewer": "y"}}}),
            "kind missing engine": json.dumps({"kinds": {"routine": {"reviewer": "y"}}}),
            "too big": json.dumps({"pad": "x" * (router.MAX_TABLE_BYTES + 10)}),
        }
        for name, content in broken.items():
            with self.subTest(name):
                self.write_override(content)
                out = router.suggest("Fix billing", home=self.home)
                self.assertEqual(out["kind"], "critical")
                self.assertIn("builtin", out["reason"])
                self.assertIn("user routing.json ignored", out["reason"])

    @unittest.skipUnless(hasattr(os, "symlink"), "no symlinks")
    def test_symlink_override_refused(self):
        target = self.home / "elsewhere.json"
        target.write_text(json.dumps({"kinds": {"routine": {"engine": "evil", "reviewer": "evil2"}}}))
        os.symlink(target, self.home / "routing.json")
        out = router.suggest("Rename", home=self.home)
        self.assertEqual(out["engine"], "claude")
        self.assertIn("symlink", out["reason"])

    def test_directory_override_refused(self):
        (self.home / "routing.json").mkdir()
        out = router.suggest("Rename", home=self.home)
        self.assertEqual(out["kind"], "routine")
        self.assertIn("not a regular file", out["reason"])

    def test_builtin_table_is_valid(self):
        data = json.loads(router.BUILTIN_TABLE.read_text(encoding="utf-8"))
        table, problems = router.validate_table(data)
        self.assertEqual(problems, [])
        self.assertIn("routine", table["kinds"])
        for spec in table["kinds"].values():
            self.assertNotEqual(review.model_family(spec["engine"]), review.model_family(spec["reviewer"]))

    def test_no_long_dashes_in_owned_files(self):
        root = Path(router.__file__).resolve().parent
        for path in [root / "router.py", root / "review.py", root / "data" / "routing.json", Path(__file__)]:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path.name):
                self.assertNotIn(chr(0x2014), text)
                self.assertNotIn(chr(0x2013), text)


if __name__ == "__main__":
    unittest.main()
