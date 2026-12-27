import contextlib
import io
import json
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from scripts import gp876_job as job
from scripts import gp876_runner as gp

SHA = "a" * 40
RUN = "GP876-SIM"
EXITS = list(job.EXITS.values())


def session(role):
    return f"{gp.SESSION_URL}session_SIMULATED{role.upper()}"


class FakeGitHub:
    """Stands in for the gh program. Answers only the REST calls the job may use."""

    def __init__(self, clock):
        self.issue = gp.MemoryIssue(clock)
        self.private = True
        self.sent = []
        self.on_post = lambda title: None  # "403", "lost", "other" or None
        self.failed_checks = 0  # privacy checks still to fail
        self.reads = 0
        self.after_post = lambda title: None

    def __call__(self, args, input=None, **kwargs):
        if args[:2] != ["gh", "api"] or "graphql" in " ".join(args):
            raise AssertionError(f"not a REST call: {args}")
        if args[2:] == [gp.REPO]:
            if self.failed_checks:
                self.failed_checks -= 1
                return subprocess.CompletedProcess(args, 1, "", "gh: no (HTTP 502)")
            return self.reply({"private": self.private})
        if args[2:] == ["--method", "POST", gp.COMMENTS, "--input", "-"]:
            body = json.loads(input)["body"]
            title = body.split("\n")[0]
            self.sent.append(title)
            fault = self.on_post(title)
            if fault == "403":
                return subprocess.CompletedProcess(args, 1, "", "gh: no (HTTP 403)")
            if fault == "other":
                record = {**job.parse(body), "time": gp.iso(self.issue.clock.time() + 1)}
                body = job.render(record)
            self.issue.post(body)
            self.after_post(title)
            if fault == "lost":
                raise subprocess.TimeoutExpired(args, 30)
            return self.reply({"id": 1})
        if args[2].startswith(gp.COMMENTS + "?per_page=100&page="):
            self.reads += 1
            page = int(args[2].rsplit("=", 1)[1])
            rows = self.issue.list()[(page - 1) * 100 : page * 100]
            return self.reply([{**c, "user": {"login": c["author"]}} for c in rows])
        raise AssertionError(f"unexpected call: {args}")

    def reply(self, data):
        return subprocess.CompletedProcess([], 0, json.dumps(data), "")


class Offline(unittest.TestCase):
    """Four roles in real threads. No process starts and nothing goes online."""

    def setUp(self):
        for target in ("socket.create_connection", "subprocess.run"):
            patch = mock.patch(target, side_effect=AssertionError("went outside"))
            patch.start()
            self.addCleanup(patch.stop)
        self.clock = gp.FastClock()
        self.github = FakeGitHub(self.clock)
        self.starts = []

    def start(self, command, timeout, **kwargs):
        """The worker process, using the real Worker on made-up pages."""
        given = dict(zip(command[4:-1:2], command[5:-1:2]))
        self.assertEqual(command[:4], [sys.executable, "-B", job.RUNNER, "worker"])
        self.assertEqual(command[-1], "--live-report")
        self.assertGreater(timeout, int(given["--timeout"]))
        self.starts.append(given["--role"])
        result = gp.Worker(
            given["--role"],
            given["--run"],
            given["--sha"],
            given["--session"],
            gp.GitHubIssue(self.github),
            gp.SyntheticSite(SHA),
            self.clock,
            timeout=int(given["--timeout"]),
            poll=int(given["--poll"]),
        ).run()
        code = 0 if result["result"] == "PROVISIONAL PASS" else 1
        output = json.dumps({"mode": "live", **result}, indent=1)
        return subprocess.CompletedProcess(command, code, output)

    def job(self, role, wait=60):
        board = job.PrivateIssue(self.github, self.clock)
        return job.Job(
            role, RUN, SHA, session(role), board, None, self.clock, timeout=wait, poll=2
        )

    def run_all(self, starts=None, wait=60):
        starts = starts or {}
        with ThreadPoolExecutor(4) as pool:
            jobs = {
                role: pool.submit(
                    job.run_job, self.job(role, wait), 60, starts.get(role, self.start)
                )
                for role in gp.WORKERS
            }
            return {role: done.result() for role, done in jobs.items()}

    def titles(self, kind=""):
        found = [c["body"].split("\n")[0] for c in self.github.issue.list()]
        return [title for title in found if title.startswith(kind)]


class FourJobs(Offline):
    def assert_no_final(self, run):
        self.assertEqual(run["live"]["result"], "HOLD", run)
        self.assertEqual(self.titles("FINAL"), [])

    def test_all_roles_finish_on_their_own(self):
        run = self.run_all()
        want = {**dict.fromkeys(gp.WORKERS, "EXIT RECORDED"), "live": "FINAL PASS"}
        self.assertEqual({r: v["result"] for r, v in run.items()}, want, run)
        self.assertEqual(sorted(self.starts), sorted(gp.WORKERS))
        self.assertEqual(
            sorted(self.titles("EXIT")), sorted(f"EXIT {RUN} {r}" for r in gp.WORKERS)
        )
        self.assertEqual(self.titles()[-1], f"FINAL-CHECK {RUN}")
        self.assertEqual(len(self.titles()), 14)
        final = job.parse(self.github.issue.list()[-1]["body"])
        self.assertEqual(set(final["exits"]), set(gp.WORKERS))
        self.assertEqual(set(final["receipts"]), set(gp.NEEDS))
        # The original final check still accepts the finished run.
        again = gp.verify_run(self.github.issue, RUN, SHA, self.clock)
        self.assertEqual(again["result"], "FINAL PASS", again)

    def test_final_waits_for_every_exit(self):
        """Hold back one role after its worker passes. LIVE must wait for it."""
        gate = threading.Event()

        def late(command, **kwargs):
            done = self.start(command, **kwargs)
            self.assertTrue(gate.wait(10))
            return done

        def watch(title):
            if title == f"EXIT {RUN} live":
                self.assertEqual(self.titles("FINAL"), [])
                threading.Timer(0.3, gate.set).start()

        self.github.after_post = watch
        run = self.run_all({"courses": late})
        self.assertEqual(run["live"]["result"], "FINAL PASS", run)
        self.assertLess(
            self.titles().index(f"EXIT {RUN} courses"),
            self.titles().index(f"FINAL-CHECK {RUN}"),
        )

    def test_http_403_is_posted_once_and_holds(self):
        for stage in (f"EXIT {RUN} courses", f"FINAL-CHECK {RUN}"):
            with self.subTest(stage):
                self.github = FakeGitHub(self.clock)
                self.github.on_post = lambda t: "403" if t == stage else None
                run = self.run_all()
                self.assertEqual(self.github.sent.count(stage), 1)
                role = "courses" if "EXIT" in stage else "live"
                self.assertIn("post: HTTP 403", run[role]["reason"])
                self.assertTrue(run[role]["hold_posted"])
                self.assert_no_final(run)

    def test_lost_response_is_read_back_not_repeated(self):
        self.github.on_post = lambda t: "lost" if t.startswith(("EXIT", "FINAL")) else None
        run = self.run_all()
        self.assertEqual(run["live"]["result"], "FINAL PASS", run)
        self.assertEqual(len(self.github.sent), len(set(self.github.sent)))
        self.assertEqual(len(self.titles()), 14)

    def test_worker_failure_posts_no_exit(self):
        def fails(command, **kwargs):
            done = self.start(command, **kwargs)
            return subprocess.CompletedProcess(command, 1, done.stdout)

        run = self.run_all({"courses": fails}, wait=30)
        self.assertEqual(run["courses"]["reason"], "the worker exited 1")
        self.assertNotIn(f"EXIT {RUN} courses", self.github.sent)
        self.assertIn("waiting for EXIT courses", run["live"]["reason"])
        self.assert_no_final(run)

    def test_killed_or_missing_worker_posts_nothing(self):
        for error in (subprocess.TimeoutExpired("x", 1), OSError()):
            start = mock.Mock(side_effect=error)
            result = job.run_job(self.job("plan"), 60, start)
            self.assertEqual(result["result"], "HOLD")
            self.assertEqual(start.call_count, 1)
        self.assertEqual(self.github.sent, [])

    def test_prior_hold_stops_everything(self):
        self.github.issue.post(f"{RUN}: HOLD")
        run = self.run_all()
        self.assertEqual({r["result"] for r in run.values()}, {"HOLD"})
        self.assertEqual({r["worker_exit"] for r in run.values()}, {1})
        self.assertEqual(self.github.sent, [])

    def test_hold_after_worker_passes(self):
        """A HOLD between the worker's exit and its EXIT, and before the final check."""

        def held(command, **kwargs):
            done = self.start(command, **kwargs)
            self.github.issue.post(f"{RUN}: HOLD")
            return done

        run = self.run_all({"live": held})
        self.assertIn("manual HOLD", run["live"]["reason"])
        self.assertFalse(run["live"]["hold_posted"])
        self.assertNotIn(f"EXIT {RUN} live", self.github.sent)
        self.assert_no_final(run)

        self.github = FakeGitHub(self.clock)
        self.github.after_post = lambda title: (
            self.github.issue.post(f"{RUN}: HOLD") if title == f"EXIT {RUN} live" else None
        )
        run = self.run_all()
        self.assertIn("manual HOLD", run["live"]["reason"])
        self.assert_no_final(run)

    def test_final_check_must_pass_and_agree(self):
        for final, reason in (
            ({"result": "HOLD", "reason": "missing LIVE"}, "final check: missing LIVE"),
            ({"result": "FINAL PASS", "receipts": {}}, "receipts changed"),
        ):
            with self.subTest(reason), mock.patch.object(
                gp, "verify_run", return_value=final
            ):
                self.github = FakeGitHub(self.clock)
                run = self.run_all()
                self.assertIn(reason, run["live"]["reason"])
                self.assert_no_final(run)

    def test_repository_must_be_private(self):
        self.github.private = False
        start = mock.Mock()
        result = job.run_job(self.job("plan"), 60, start)
        self.assertIn("not private", result["reason"])
        start.assert_not_called()

    def test_repository_goes_public_during_the_wait(self):
        """No job may post after that, not even a HOLD notice."""

        def expose(title):
            if title == f"EXIT {RUN} live":
                self.github.private = False

        self.github.after_post = expose
        run = self.run_all()
        self.assertIn("not private", run["live"]["reason"])
        self.assertFalse(run["live"]["hold_posted"])
        self.assertEqual(self.github.sent[-1], f"EXIT {RUN} live")

    def test_privacy_check_is_retried_then_fails_closed(self):
        self.github.failed_checks = 2
        self.assertEqual(self.run_all()["live"]["result"], "FINAL PASS")
        self.github = FakeGitHub(self.clock)
        self.github.failed_checks = 3
        start = mock.Mock()
        result = job.run_job(self.job("plan"), 60, start)
        self.assertIn("could not confirm", result["reason"])
        start.assert_not_called()


class Records(Offline):
    """Each fault is injected into one otherwise valid finished run."""

    @classmethod
    def setUpClass(cls):
        with mock.patch("subprocess.run", side_effect=AssertionError):
            maker = Offline()
            maker.clock = gp.FastClock()
            maker.github, maker.starts = FakeGitHub(maker.clock), []
            run = maker.run_all()
        assert run["live"]["result"] == "FINAL PASS", run
        cls.good, cls.now = maker.github.issue.list(), maker.clock.time()
        cls.output = run["courses"]["worker"]

    def setUp(self):
        super().setUp()
        self.comments = [dict(c) for c in self.good]

    def check(self, now=None):
        now = now or self.now
        found = gp.check_run(self.comments, RUN, SHA, now)
        return job.check_records(self.comments, found, RUN, SHA, now)

    def holds(self, reason, now=None):
        with self.assertRaisesRegex(gp.Hold, reason):
            self.check(now)

    def comment(self, title):
        return next(c for c in self.comments if c["body"].startswith(title + "\n"))

    def change(self, title, **fields):
        comment = self.comment(title)
        comment["body"] = job.render({**job.parse(comment["body"]), **fields})

    def test_good(self):
        self.assertEqual(set(self.check()), {*gp.NEEDS, *EXITS, job.FINAL})

    def test_wrong_fields(self):
        values = {
            "sha": "b" * 40,
            "session": session("other"),
            "runner": "0" * 40,
            "job": "0" * 40,
            "receipts": {},
            "result": "PASS",
            "extra": None,
        }
        titles = [f"EXIT {RUN} courses", f"EXIT {RUN} live", f"FINAL-CHECK {RUN}"]
        for title in titles:
            for field, value in values.items():
                with self.subTest(title=title, field=field):
                    self.setUp()
                    self.change(title, **{field: value})
                    self.holds(f"wrong {field}")
        for value in (1, False, "0"):
            self.setUp()
            self.change(titles[0], exit_status=value)
            self.holds("wrong exit_status")

    def test_edited_author_and_duplicate(self):
        for title in (f"EXIT {RUN} path", f"FINAL-CHECK {RUN}"):
            self.setUp()
            self.comment(title)["updated_at"] = "2099-01-01T00:00:00Z"
            self.holds("was edited")
            self.setUp()
            self.comment(title)["author"] = "someone"
            self.holds("wrong author")
            self.setUp()
            self.comments.append({**self.comment(title), "id": 9999})
            self.holds("duplicate")

    def test_exit_before_its_last_receipt(self):
        self.comment(f"EXIT {RUN} live")["id"] = 1
        self.holds("came before its last receipt")
        self.setUp()
        early = self.comment(f"EXIT {RUN} live")
        early["created_at"] = early["updated_at"] = self.comments[0]["created_at"]
        last = self.comment(f"{RUN} LIVE PASS")["created_at"]
        self.assertLess(early["created_at"], last)
        self.holds("came before its last receipt")
        self.setUp()
        self.comments.remove(self.comment(f"EXIT {RUN} plan"))
        self.holds("FINAL-CHECK came before EXIT plan")

    def test_stale_and_times(self):
        self.change(f"EXIT {RUN} plan", time=gp.iso(self.now - 1000))
        self.holds("times out of order")
        self.setUp()
        self.change(f"EXIT {RUN} plan", time=gp.iso(self.now + 1000))
        self.holds("times out of order")
        self.setUp()
        self.holds("stale", self.now + gp.MAX_AGE + 60)
        exits = self.comment(f"EXIT {RUN} courses")
        late = gp.iso(self.now + 600)[:19] + "Z"
        exits["created_at"] = exits["updated_at"] = late
        self.holds("posted too late", self.now + 610)

    def test_hand_written_record_is_not_accepted(self):
        for body in (
            f"EXIT {RUN} courses 2764922 exit status 0",
            f"**exit {RUN} courses**",
            f"1. EXIT {RUN} courses failed, exit status 1",
            f"Recovered EXIT {RUN} courses",
            f"FINAL CHECK {RUN}",
            self.comment(f"EXIT {RUN} plan")["body"] + "\nextra",
        ):
            with self.subTest(body[:40]):
                self.comments = [dict(c) for c in self.good]
                self.comments.append({**self.comments[-1], "id": 9999, "body": body})
                self.holds("malformed")

    def test_other_runs_are_ignored(self):
        for body in (f"EXIT {RUN}2 plan", "EXIT", "", "FINAL-CHECK GP876-R4 x"):
            self.comments.append({**self.comments[0], "id": 9999, "body": body})
            self.check()

    def test_missing_receipt_after_the_worker_passed(self):
        self.comments.remove(self.comment(f"{RUN} COURSES PASS"))
        self.comments.insert(6, {**self.comments[0], "id": 1, "body": "filler"})
        self.github.issue.comments = self.comments[:8]
        self.clock.base = self.now - 1
        result = self.job("courses").finish(self.output, self.clock.time())
        self.assertIn("reported is missing", result["reason"])
        self.assertFalse([t for t in self.github.sent if t.startswith("EXIT")])

    def test_exit_posted_by_another_job(self):
        self.github.on_post = lambda t: "other" if t.startswith("EXIT") else None
        self.assertIn("by another job", self.finish()["reason"])
        self.assertEqual(self.github.sent.count(f"EXIT {RUN} courses"), 1)

    def test_deadline_stops_the_post_and_the_search(self):
        self.assertEqual(self.finish(timeout=0)["reason"], "timed out")
        self.assertEqual(self.github.sent, [f"{RUN} COURSES HOLD"])
        self.github = FakeGitHub(self.clock)
        self.github.on_post = lambda t: "403" if t.startswith("EXIT") else None
        self.assertIn("could not confirm", self.finish(timeout=3)["reason"])
        self.assertLess(self.github.reads, 7)  # 8 if it ignored the deadline

    def finish(self, output=None, **changes):
        """Finish courses again on the state just after its worker exited."""
        own = self.job("courses", wait=30)
        for name, value in changes.items():
            setattr(own, name, value)
        last = self.comments.index(self.comment(f"{RUN} COURSES PASS"))
        self.github.issue.comments = self.comments[: last + 1]
        self.clock.base = self.now - 1
        return own.finish(output or self.output, self.clock.time())

    def test_mismatched_worker_report(self):
        self.assertEqual(self.finish()["result"], "EXIT RECORDED")
        good = json.loads(self.output)
        for change, reason in (
            ({"mode": "offline preview, nothing sent"}, "wrong mode"),
            ({"run": "GP876-X"}, "wrong run"),
            ({"role": "path"}, "wrong role"),
            ({"sha": "b" * 40}, "wrong sha"),
            ({"result": "HOLD"}, "wrong result"),
            ({"receipts": {**good["receipts"], "COURSES": 1}}, "wrong receipts"),
            ({"receipts": {}}, "wrong receipts"),
        ):
            with self.subTest(reason):
                self.github = FakeGitHub(self.clock)
                result = self.finish(json.dumps({**good, **change}))
                self.assertIn(reason, result["reason"])
                self.assertEqual(self.github.sent, [f"{RUN} COURSES HOLD"])
        self.github = FakeGitHub(self.clock)
        self.assertIn("could not be read", self.finish("not json")["reason"])

    def test_mismatched_session(self):
        result = self.finish(session=session("other"))
        self.assertIn("another session", result["reason"])
        self.assertEqual(self.github.sent, [f"{RUN} COURSES HOLD"])

    def test_changed_or_removed_after_reading(self):
        for change in ("edit", "remove"):
            with self.subTest(change):
                own = self.job("live")
                self.clock.base = self.now - 1
                self.github.issue.comments = [dict(c) for c in self.good]
                own.snapshot()
                if change == "edit":
                    self.github.issue.comments[-2]["body"] = "gone"
                else:
                    del self.github.issue.comments[-2]
                with self.assertRaisesRegex(gp.Hold, "changed or removed"):
                    own.snapshot()

    def test_existing_exit_is_never_posted_again(self):
        own = self.job("courses")
        self.clock.base = self.now - 1
        self.github.issue.comments = self.comments
        result = own.finish(self.output, self.clock.time())
        self.assertIn("already exists", result["reason"])
        self.assertEqual(self.github.sent, [f"{RUN} COURSES HOLD"])


class CommandLine(unittest.TestCase):
    ARGS = ["--role", "plan", "--run", RUN, "--sha", SHA]
    ENV = {"CLAUDE_CODE_REMOTE_SESSION_ID": "cse_TESTONLY1"}

    def main(self, *args, env=ENV):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                code = job.main(list(args), env)
            except SystemExit as error:
                code = error.code
        return code, output.getvalue()

    def test_offline_without_opt_in(self):
        with mock.patch("subprocess.run", side_effect=AssertionError):
            code, output = self.main(*self.ARGS)
        self.assertEqual(code, 0)
        self.assertIn("session_TESTONLY1", output)

    def test_bad_input(self):
        for args, env in (
            (self.ARGS, {}),
            (self.ARGS[:4], self.ENV),
            ([*self.ARGS, "--session", session("x")], self.ENV),
            ([*self.ARGS, "--wait", "5"], self.ENV),
            ([*self.ARGS, "--run", RUN + "-"], self.ENV),
        ):
            self.assertEqual(self.main(*args, env=env)[0], 2)

    def test_live_uses_one_worker_and_reports_failure(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            if command[0] == "gh":
                return subprocess.CompletedProcess(command, 0, '{"private": true}')
            return subprocess.CompletedProcess(command, 1, '{"result": "HOLD"}\n')

        with mock.patch("subprocess.run", run):
            code, output = self.main(*self.ARGS, "--live-report")
        self.assertEqual(code, 1)
        self.assertIn("the worker exited 1", output)
        self.assertEqual([c[0] for c in calls], ["gh", sys.executable])

    def test_real_runner_accepts_the_command(self):
        """Start the real process without --live-report, which is offline."""
        url = gp.SESSION_URL + "session_TESTONLY1"
        command = job.worker_command("path", RUN, SHA, url, 900, 5)
        self.assertEqual(command.pop(), "--live-report")
        done = subprocess.run(
            command, capture_output=True, text=True, env=self.ENV, timeout=30
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["session"], url)

    def test_version_is_the_git_blob_id(self):
        done = subprocess.run(
            ["git", "hash-object", job.RUNNER, job.__file__],
            capture_output=True,
            text=True,
        )
        self.assertEqual(done.stdout.split(), list(job.VERSIONS.values()))


if __name__ == "__main__":
    unittest.main()
