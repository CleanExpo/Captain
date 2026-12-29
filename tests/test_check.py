import unittest
from scripts.check import gaps, STEPS


class Record(unittest.TestCase):
    def setUp(self):
        rev = "a" * 40
        self.d = dict(revision=rev, builder="claude-opus-5-6")
        for k in STEPS:
            self.d[k] = {
                "revision": rev,
                "pass": True,
                "evidence": "https://linear.app/example/issue/TEST-1"
                if k == "linear"
                else "https://github.com/CleanExpo/Captain/blob/"
                + "b" * 40
                + "/evidence/"
                + rev
                + "/"
                + k
                + "/report.json",
                "environment": "production",
            }
        self.d["builder_session"] = "session_builder01"
        self.d["claude_review"]["session"] = "session_claude01"
        self.d["codex_review"]["session"] = "session_codex01"
        self.d["observation"]["minutes"] = 30
        self.d["claude_review"]["model"] = "claude-sonnet-5-6"
        self.d["codex_review"]["model"] = "gpt-6.3-astra"

    def test_complete(self):
        self.assertEqual(gaps(self.d), [])

    def test_all_steps(self):
        for k in STEPS:
            for field, value in [
                ("revision", "b" * 40),
                ("pass", "true"),
                ("evidence", " "),
                ("pass", False),
            ]:
                with self.subTest(k=k, field=field, value=value):
                    self.assertTrue(gaps({**self.d, k: {**self.d[k], field: value}}))
            self.assertTrue(gaps({**self.d, k: None}))

    def test_same_family(self):
        self.d["codex_review"]["model"] = "claude-fable-5-2"
        self.assertTrue(gaps(self.d))

    def test_auto(self):
        self.d["builder"] = "auto"
        self.assertTrue(gaps(self.d))

    def test_reused(self):
        self.d["journey"]["evidence"] = self.d["deploy"]["evidence"]
        self.assertTrue(gaps(self.d))

    def test_preview(self):
        self.d["deploy"]["environment"] = "staging"
        self.assertTrue(gaps(self.d))

    def test_malformed(self):
        for x in [None, {}, [], {"revision": "abc"}]:
            self.assertTrue(gaps(x))

    def test_placeholders(self):
        for k in STEPS:
            self.d[k]["evidence"] = "todo " + k
        self.assertTrue(gaps(self.d))

    def test_review_reuses_builder_session(self):
        for k in ("claude_review", "codex_review"):
            for same in (
                "session_builder01",
                "SESSION_BUILDER01",
                "cse_builder01",
            ):
                with self.subTest(k=k, same=same):
                    d = {**self.d, k: {**self.d[k], "session": same}}
                    self.assertEqual(gaps(d), ["reused session"])

    def test_reviews_share_session(self):
        self.d["codex_review"]["session"] = self.d["claude_review"]["session"]
        self.assertEqual(gaps(self.d), ["reused session"])

    def test_session_missing_or_malformed(self):
        for bad in (None, "", " ", "todo", 12345678, ["session_builder01"]):
            with self.subTest(bad=bad):
                self.assertEqual(
                    gaps({**self.d, "builder_session": bad}), ["builder session"]
                )
                for k in ("claude_review", "codex_review"):
                    d = {**self.d, k: {**self.d[k], "session": bad}}
                    self.assertEqual(gaps(d), [k + " session"])
        del self.d["builder_session"]
        self.assertEqual(gaps(self.d), ["builder session"])

    def test_observation_missing_or_short(self):
        for bad in (None, 0, 29, -30, True, "30", 29.9, float("inf"), float("nan")):
            with self.subTest(bad=bad):
                d = {**self.d, "observation": {**self.d["observation"], "minutes": bad}}
                self.assertEqual(gaps(d), ["observation minutes"])
        del self.d["observation"]["minutes"]
        self.assertEqual(gaps(self.d), ["observation minutes"])

    def test_one_session_and_no_observation(self):
        for k in ("claude_review", "codex_review"):
            self.d[k]["session"] = self.d["builder_session"]
        self.d["observation"]["minutes"] = 0
        self.assertEqual(gaps(self.d), ["observation minutes", "reused session"])
