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
