import contextlib
import copy
import io
import json
import subprocess
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from scripts import gp876_runner as gp

SHA = "a" * 40
RUN = "GP876-SIM"
SESSION = gp.SESSION_URL + "session_TESTONLY1"
COURSE = next(iter(gp.COURSES))


def results(run):
    return {role: result["result"] for role, result in run.items()}


# A worker cannot see what is posted after it exits, so its pass is provisional.
ALL_PASS = dict.fromkeys(gp.WORKERS, "PROVISIONAL PASS")


class FourWorkers(unittest.TestCase):
    """End to end, in real threads, with no network."""

    def setUp(self):
        for target in ("socket.create_connection", "subprocess.run"):
            patch = mock.patch(target, side_effect=AssertionError("went online"))
            patch.start()
            self.addCleanup(patch.stop)
        self.clock = gp.FastClock()
        self.board = gp.MemoryIssue(self.clock)

    def simulate(self, **kwargs):
        return gp.simulate(self.board, clock=self.clock, **kwargs)

    def titles(self):
        return [c["body"].split("\n")[0] for c in self.board.comments]

    def test_pass_in_order(self):
        run = self.simulate()
        self.assertEqual(results(run), ALL_PASS, run)
        stages = [t.removeprefix(RUN + " ").removesuffix(" PASS") for t in self.titles()]
        self.assertEqual(set(stages[:4]), set(gp.READY.values()))
        self.assertEqual(stages[4:6], ["PLAN", "GOAL"])
        self.assertEqual(set(stages[6:8]), {"PATH", "COURSES"})
        self.assertEqual(stages[8:], ["LIVE"])
        live = gp.parse(self.board.comments[-1]["body"])
        self.assertEqual(set(live["evidence"]["pages"]), set(gp.PAGES))
        sessions = {gp.parse(c["body"])["session"] for c in self.board.comments}
        self.assertEqual(len(sessions), 4)

    def test_timing_is_split(self):
        clock = self.clock

        class SlowStart(gp.SyntheticSite):
            def get(self, path):
                clock.sleep(2)
                return super().get(path)

        run = self.simulate(sites={"plan": SlowStart(SHA)})
        timing = run["live"]["timing"]
        self.assertAlmostEqual(
            timing["startup_s"] + timing["plan_to_live_s"], timing["full_s"], 2
        )
        self.assertEqual(set(timing["worker_ready_s"]), set(gp.WORKERS))
        self.assertIn("no speed-up is claimed", timing["note"])

    def test_path_and_courses_overlap(self):
        both = threading.Barrier(2, timeout=5)

        class Meet(gp.SyntheticSite):
            def get(self, path):
                if path in ("/pathway", COURSE):
                    both.wait()
                return super().get(path)

        site = Meet(SHA)
        run = self.simulate(sites={"path": site, "courses": site})
        self.assertEqual(results(run), ALL_PASS, run)

    def test_wrong_price_stops_live(self):
        class Dearer(gp.SyntheticSite):
            def get(self, path):
                return super().get(path).replace("29 AUD", "39 AUD")

        run = self.simulate(sites={"courses": Dearer(SHA)})
        self.assertEqual(run["courses"]["result"], "HOLD")
        self.assertIn("conflicting amount $39", run["courses"]["reason"])
        self.assertEqual(run["live"]["result"], "HOLD")
        self.assertEqual(sum(t.endswith("HOLD") for t in self.titles()), 1)

    def test_live_rechecks_for_itself(self):
        class Gone(gp.SyntheticSite):
            def get(self, path):
                if path == COURSE:
                    raise gp.Hold("page gone")
                return super().get(path)

        run = self.simulate(sites={"live": Gone(SHA)})
        self.assertEqual(results(run), {**ALL_PASS, "live": "HOLD"})

    def test_build_changes_during_check(self):
        class Moves(gp.SyntheticSite):
            def get(self, path):
                if path == "/pathway":
                    self.sha = "b" * 40
                return super().get(path)

        run = self.simulate(sites={"path": Moves(SHA)})
        self.assertEqual(run["path"]["stage"], "PATH")
        self.assertIn("health was", run["path"]["reason"])
        self.assertEqual(run["live"]["result"], "HOLD")

    def flaky(self, method, failures, after=False):
        """Fail the first calls, either before or after they take effect."""
        real, count, lock = getattr(self.board, method), [failures], threading.Lock()

        def call(*args):
            with lock:
                count[0] -= 1
                fail = count[0] >= 0
            if fail and not after:
                raise gp.TransportError("injected")
            value = real(*args)
            if fail:
                raise gp.TransportError("injected")
            return value

        return mock.patch.object(self.board, method, call)

    def test_lost_reply_is_not_posted_twice(self):
        with self.flaky("post", 3, after=True):
            run = self.simulate()
        self.assertEqual(results(run), ALL_PASS, run)
        self.assertEqual(len(self.board.comments), 9)

    def passes_sent(self, sent):
        titles = [body.split("\n")[0] for body in sent]
        return [title for title in titles if title.endswith("PASS")]

    def test_failed_post_is_never_repeated(self):
        sent = []

        def post(body):
            sent.append(body)
            raise gp.TransportError("injected")

        with mock.patch.object(self.board, "post", post):
            result = self.worker(timeout=60).run()
        self.assertEqual(result["result"], "HOLD")
        self.assertIn("could not confirm", result["reason"])
        self.assertEqual(self.passes_sent(sent), [RUN + " READY PLAN PASS"])

    def test_lost_reply_then_stale_reads(self):
        """The post lands, its reply is lost, and reads lag behind."""
        for lag, outcome in ((3, "PASS"), (10**6, "HOLD")):
            with self.subTest(lag=lag):
                self.board.comments.clear()
                sent, stale = [], [lag]
                real_post, real_list = self.board.post, self.board.list

                def post(body):
                    sent.append(body)
                    real_post(body)
                    raise gp.TransportError("reply lost")

                def lagging():
                    stale[0] -= bool(sent)
                    return real_list() if stale[0] < 0 else []

                worker = self.worker(timeout=60)
                worker.start, worker.deadline = self.clock.time(), float("inf")
                with (
                    mock.patch.object(self.board, "post", post),
                    mock.patch.object(self.board, "list", lagging),
                ):
                    try:
                        worker.step("READY PLAN")
                        result = "PASS"
                    except gp.Hold:
                        result = "HOLD"
                self.assertEqual(result, outcome)
                self.assertEqual(len(self.passes_sent(sent)), 1)

    def test_failed_read_is_retried(self):
        with self.flaky("list", 2):
            self.assertEqual(results(self.simulate()), ALL_PASS)

    def test_dead_transport_holds(self):
        for method in ("post", "list"):
            with self.subTest(method), self.flaky(method, 10**6):
                run = self.simulate(timeout=15)
                self.assertEqual(set(results(run).values()), {"HOLD"}, run)
        self.assertEqual(self.board.comments, [])

    def test_unconfirmed_receipt_holds(self):
        real = self.board.post
        drop = lambda body: None if " COURSES PASS" in body else real(body)
        # READY COURSES must still arrive.
        keep = lambda body: real(body) if "READY" in body[:20] else drop(body)
        with mock.patch.object(self.board, "post", keep):
            run = self.simulate(timeout=40)
        self.assertIn("could not confirm", run["courses"]["reason"])
        self.assertEqual(run["live"]["result"], "HOLD")

    def test_reused_run_id_holds(self):
        self.simulate()
        run = self.simulate()
        self.assertEqual(set(results(run).values()), {"HOLD"})

    def worker(self, role="plan", **limits):
        site = gp.SyntheticSite(SHA)
        limits = {"timeout": 6, "poll": 2, **limits}
        return gp.Worker(
            role, RUN, SHA, SESSION, self.board, site, self.clock, **limits
        )

    def test_manual_hold_stops_workers_without_another_post(self):
        self.board.post("**GP876-SIM LIVE HOLD**\n\nStopped by the owner.")
        run = self.simulate()
        self.assertEqual(set(results(run).values()), {"HOLD"})
        self.assertEqual(len(self.board.comments), 1)

    def test_existing_stage_is_never_posted_again(self):
        self.simulate()
        before = self.board.list()
        first = next(c for c in before if c["body"].startswith(RUN + " PLAN "))
        worker = self.worker()
        worker.start = self.clock.time()
        worker.deadline = worker.start + 60
        worker.session = gp.parse(first["body"])["session"]
        worker.site = mock.Mock(get=mock.Mock(side_effect=AssertionError("fetched")))
        with self.assertRaisesRegex(gp.Hold, "PLAN already exists"):
            worker.step("PLAN")
        # Straight to publish, as when the stage appears during the page checks.
        with self.assertRaisesRegex(gp.Hold, "PLAN already exists"):
            worker.publish(gp.parse(first["body"]))
        self.assertEqual(self.board.list(), before)

    def test_missing_worker_times_out(self):
        result = self.worker().run()
        self.assertEqual(result["result"], "HOLD")
        self.assertIn("timed out waiting for READY", result["reason"])
        self.assertTrue(result["hold_posted"])
        self.assertEqual(self.titles(), [RUN + " READY PLAN PASS", RUN + " PLAN HOLD"])

    def test_receipt_changed_after_reading(self):
        self.simulate()
        for change in ("edit", "delete"):
            with self.subTest(change):
                saved = copy.deepcopy(self.board.comments)
                worker = self.worker()
                worker.snapshot()
                if change == "edit":
                    self.board.comments[-1]["body"] = "gone"
                else:
                    self.board.comments.pop()
                with self.assertRaisesRegex(gp.Hold, "changed or removed"):
                    worker.snapshot()
                self.board.comments[:] = saved


class Receipts(unittest.TestCase):
    """Each fault is injected into one otherwise valid finished run."""

    @classmethod
    def setUpClass(cls):
        clock = gp.FastClock()
        board = gp.MemoryIssue(clock)
        assert results(gp.simulate(board, clock=clock)) == ALL_PASS
        cls.good, cls.now = board.comments, clock.time()

    def setUp(self):
        self.comments = copy.deepcopy(self.good)

    def check(self, now=None):
        return gp.check_run(self.comments, RUN, SHA, now or self.now)

    def comment(self, stage):
        title = f"{RUN} {stage} PASS\n"
        return next(c for c in self.comments if c["body"].startswith(title))

    def change(self, stage, **fields):
        comment = self.comment(stage)
        comment["body"] = gp.render({**gp.parse(comment["body"]), **fields})

    def holds(self, reason, now=None):
        with self.assertRaisesRegex(gp.Hold, reason):
            self.check(now)

    def test_good_run(self):
        self.assertEqual(set(self.check()), set(gp.NEEDS))

    def test_other_comments_are_ignored(self):
        self.comments.append({**self.comments[0], "id": 9999, "body": "GP876-R3 X"})
        self.check()

    def test_wrong_fields(self):
        for stage in ("READY PATH", "PLAN", "COURSES", "LIVE"):
            for field, value in {
                "sha": "b" * 40,
                "criteria": "0" * 64,
                "role": "nobody",
                "session": SESSION + "X" if stage != "READY PATH" else "",
                "predecessors": {"PLAN": 1},
                "status": "MAYBE",
                "evidence": {"health": [], "pages": {}},
            }.items():
                with self.subTest(stage=stage, field=field):
                    self.setUp()
                    self.change(stage, **{field: value})
                    self.holds("COURSES|PLAN|LIVE|READY PATH|malformed")

    def test_wrong_run_inside_body(self):
        comment = self.comment("PLAN")
        comment["body"] = comment["body"].replace(f'"run": "{RUN}"', '"run": "GP876-X"')
        self.holds("malformed")

    def test_shared_session(self):
        first = gp.parse(self.comments[0]["body"])["session"]
        second = gp.parse(self.comments[1]["body"])["stage"]
        self.change(second, session=first)
        self.holds("own session")

    def test_missing(self):
        for stage in ("READY LIVE", "PLAN", "GOAL", "PATH", "COURSES"):
            with self.subTest(stage):
                self.setUp()
                self.comments.remove(self.comment(stage))
                self.holds("came before " + stage)

    def test_duplicate(self):
        self.comments.append({**self.comment("GOAL"), "id": 9999})
        self.holds("GOAL is duplicated")

    def test_edited(self):
        self.comment("GOAL")["updated_at"] = "2099-01-01T00:00:00Z"
        self.holds("was edited")

    def test_wrong_author(self):
        self.comment("GOAL")["author"] = "someone"
        self.holds("wrong author")

    def test_reordered(self):
        plan, goal = self.comment("PLAN"), self.comment("GOAL")
        plan["id"], goal["id"] = goal["id"], plan["id"]
        self.holds("GOAL comment .* came before PLAN")

    def test_stale_run(self):
        self.holds("stale", now=self.now + gp.MAX_AGE + 60)

    def test_future_run(self):
        self.holds("future", now=self.now - 600)

    def test_stale_evidence(self):
        old = gp.iso(self.now - gp.MAX_POST_DELAY - 60)
        self.change("READY PLAN", started=old, finished=old)
        self.holds("stale evidence")

    def test_old_start_with_fresh_finish(self):
        # Only the start is old, so the finish alone looks fresh.
        for stage, age in (("READY PLAN", 86400), ("READY LIVE", 300)):
            with self.subTest(stage):
                self.setUp()
                self.change(stage, started=gp.iso(self.now - age))
                self.holds("implausibly long")

    def test_long_gated_stage(self):
        # Every gate is met, but the check claims to have run for ten minutes.
        for comment in self.comments:
            if comment["id"] <= self.comment("GOAL")["id"]:
                receipt = gp.parse(comment["body"])
                for field in ("started", "finished"):
                    receipt[field] = gp.iso(gp.seconds(receipt[field]) - 600)
                stamp = gp.iso(gp.seconds(comment["created_at"]) - 600)
                comment.update(created_at=stamp, updated_at=stamp)
                comment["body"] = gp.render(receipt)
        self.change("COURSES", started=gp.iso(self.now - 590))
        self.holds("COURSES .* implausibly long")

    def test_timing_is_never_negative(self):
        # Worker clocks run ahead of GitHub, inside the allowed skew.
        plan = gp.seconds(self.comment("PLAN")["created_at"])
        ahead = gp.iso(plan + 3)
        for stage in gp.READY.values():
            comment = self.comment(stage)
            comment["created_at"] = comment["updated_at"] = gp.iso(plan)
            self.change(stage, started=ahead, finished=ahead)
        timing = gp.timing(self.check())
        self.assertIsNone(timing["startup_s"])
        self.assertIsNone(timing["full_s"])
        self.assertGreaterEqual(timing["plan_to_live_s"], 0)
        self.assertGreaterEqual(min(timing["worker_ready_s"].values()), 0)

    def test_evidence_gathered_before_gate(self):
        self.change("GOAL", started=gp.iso(self.now - 100))
        self.holds("started before PLAN")

    def test_hold_wins(self):
        body = gp.render({**gp.parse(self.comment("LIVE")["body"]), "status": "HOLD"})
        self.comments.append({**self.comment("LIVE"), "id": 9999, "body": body})
        self.holds("LIVE reported HOLD")

    def test_manual_hold(self):
        for body in (
            f"{RUN}: HOLD",
            f"**{RUN} LIVE HOLD**",
            f"**{RUN}**: HOLD. Price looks wrong.",
            f"## {RUN} COURSES: HOLD",
            f"{RUN} HOLD",
            f"{RUN} \u2014 hold",
            f"\n> {RUN} READY PATH HOLD",
            f"Update from the owner\n\n- **{RUN}: HOLD**",
            f"HOLD {RUN}",
            f"**HOLD: {RUN}**",
            f"HOLD LIVE {RUN}",
            f"Update: {RUN}: HOLD",
            f"1. {RUN}: HOLD",
            f"2) HOLD {RUN}",
            f"* {RUN} LIVE HOLD",
            f"- [ ] {RUN}: HOLD",
            f"\U0001f6d1 {RUN}: HOLD",
            f"\u26a0\ufe0f **{RUN} LIVE HOLD**",
            f":octagonal_sign: {RUN}: HOLD",
            f"| {RUN} | HOLD |",
            f"| Run | Stage | Result |\n|---|---|---|\n| `{RUN}` | LIVE | **HOLD** |",
            f"| 1 | {RUN} | price differs | LIVE HOLD |",
            f"| HOLD | {RUN} |",
            f"{RUN} | LIVE | HOLD",
        ):
            with self.subTest(body):
                self.setUp()
                self.comments.append({**self.comments[0], "id": 9999, "body": body})
                self.holds("manual HOLD in comment 9999")

    def test_other_runs_do_not_hold_this_one(self):
        for body in (
            f"{RUN}2: HOLD",
            f"**{RUN}-B LIVE HOLD**",
            f"{RUN}-HOLD LIVE PASS",
            "GP876-R3 HOLD",
            f"X{RUN}: HOLD",
            f"GP876-R3: HOLD, unlike {RUN}",
            f"GP876-R3: HOLD. {RUN}: PASS",
            f"HOLD {RUN}2",
            f"HOLD GP876-R3, not {RUN}",
            f"Update: {RUN}-B: HOLD",
            f"No {RUN} HOLD was posted",
            f"Notes on {RUN}. Please HOLD the door",
            f"HOLD\n\n{RUN} is mentioned later",
            f"| GP876-R3 | HOLD |\n| {RUN} | PASS |",
            f"| {RUN} | PASS | GP876-R3 | HOLD |",
            f"| {RUN} | no HOLD seen |",
        ):
            with self.subTest(body):
                self.setUp()
                self.comments.append({**self.comments[0], "id": 9999, "body": body})
                self.check()

    def test_long_comments_are_read_quickly(self):
        size = 60_000  # close to GitHub's comment limit
        for body in (
            RUN + " " * size + "x",
            RUN + "\n" * size + "x",
            " " * size + "x",
            f"{RUN} LIVE" + " *" * (size // 2) + "x",
            f"{RUN} " * (size // len(RUN)),
            "|" * size,
            "-" * size,
            ":" * size,
            ":a" * (size // 2),
        ):
            with self.subTest(body[:20]):
                began = time.perf_counter()
                gp.about_run(body, RUN)
                gp.manual_hold(body, RUN)
                self.assertLess(time.perf_counter() - began, 0.5)

    def test_unknown_fields(self):
        for stage in ("READY PATH", "GOAL", "LIVE"):
            evidence = gp.parse(self.comment(stage)["body"])["evidence"]
            for change in (
                {"approved": True},
                {"evidence": {**evidence, "note": "x"}},
            ):
                with self.subTest(stage=stage, change=list(change)):
                    self.setUp()
                    self.change(stage, **change)
                    self.holds("unknown or missing fields")
        for page in ("/pathway", COURSE):
            with self.subTest(page):
                self.setUp()
                evidence = gp.parse(self.comment("LIVE")["body"])["evidence"]
                extra = "amounts" if page == "/pathway" else "note"
                evidence["pages"][page][extra] = []
                self.change("LIVE", evidence=evidence)
                self.holds("matching page evidence")

    def test_unreadable_comment_for_this_run(self):
        for body in (f"{RUN}: all good", f"**{RUN} LIVE PASS**"):
            with self.subTest(body):
                self.setUp()
                self.comments.append({**self.comments[0], "id": 9999, "body": body})
                self.holds("malformed")

    def verify(self, *extra, sha=SHA, fail=0, now=None):
        """Run the real command over a fake gh and record what it asks for."""
        self.calls, failures = [], [fail]

        def gh(args, **kwargs):
            self.calls.append((args, kwargs["input"]))
            if args[-1] == gp.REPO:
                reply = {"private": True}
            elif failures[0]:
                failures[0] -= 1
                return subprocess.CompletedProcess(args, 1, "", "HTTP 502")
            else:
                reply = [{**c, "user": {"login": c["author"]}} for c in self.comments]
            return subprocess.CompletedProcess(args, 0, json.dumps(reply), "")

        out = io.StringIO()
        with (
            mock.patch("subprocess.run", gh),
            mock.patch("socket.create_connection", side_effect=AssertionError),
            mock.patch.object(gp.Clock, "time", lambda: now or self.now),
            mock.patch.object(gp.Clock, "sleep", lambda duration: None),
            contextlib.redirect_stdout(out),
        ):
            code = gp.main(["--verify-run", RUN, "--sha", sha, *extra], {})
        for args, sent in self.calls:
            self.assertEqual((len(args), args[:2], sent), (3, ["gh", "api"], None))
        return code, json.loads(out.getvalue())

    def test_final_pass(self):
        code, output = self.verify()
        self.assertEqual((code, output["result"]), (0, "FINAL PASS"), output)
        self.assertEqual(set(output["receipts"]), set(gp.NEEDS))
        self.assertIn("plan_to_live_s", output["timing"])

    def test_final_check_catches_late_duplicates(self):
        for stage in gp.NEEDS:
            with self.subTest(stage):
                self.setUp()
                self.comments.append({**self.comment(stage), "id": 9999})
                code, output = self.verify()
                self.assertEqual((code, output["result"]), (1, "HOLD"))
                self.assertIn("duplicated in comment 9999", output["reason"])

    def test_final_check_needs_every_stage(self):
        for stage in gp.NEEDS:
            with self.subTest(stage):
                self.setUp()
                self.comments.remove(self.comment(stage))
                code, output = self.verify()
                self.assertEqual((code, output["result"]), (1, "HOLD"))
                self.assertIn(stage, output["reason"])
        self.comments.clear()
        self.assertEqual(self.verify()[0], 1)

    def test_final_check_rejects_late_hold_edit_age_and_revision(self):
        late = {**self.comments[0], "id": 9999, "body": f"{RUN}: HOLD"}
        self.comments.append(late)
        self.assertIn("manual HOLD", self.verify()[1]["reason"])
        self.setUp()
        self.comment("LIVE")["updated_at"] = "2099-01-01T00:00:00Z"
        self.assertIn("edited", self.verify()[1]["reason"])
        self.setUp()
        self.assertIn("wrong sha", self.verify(sha="b" * 40)[1]["reason"])
        old = self.verify(now=self.now + gp.MAX_AGE + 60)
        self.assertIn("stale", old[1]["reason"])

    def test_final_check_reads_are_bounded(self):
        self.assertEqual(self.verify(fail=2)[0], 0)
        code, output = self.verify(fail=99)
        self.assertEqual((code, output["result"]), (1, "HOLD"))
        self.assertEqual(len(self.calls), 1 + gp.READ_ATTEMPTS)

    def test_receipts_say_provisional(self):
        for comment in self.comments:
            self.assertIn("Provisional", comment["body"].split("```")[0])

    def test_wrong_page_evidence(self):
        evidence = gp.parse(self.comment("COURSES")["body"])["evidence"]
        for change in ({"price": "$39 AUD"}, {"amounts": ["$29", "$39"]}):
            with self.subTest(change):
                self.setUp()
                bad = copy.deepcopy(evidence)
                bad["pages"][COURSE].update(change)
                self.change("COURSES", evidence=bad)
                self.holds("matching page evidence")

    def test_free_text_and_extra_text(self):
        for body in (RUN + " PLAN PASS\n\nlooks fine", None):
            with self.subTest(body):
                self.setUp()
                comment = self.comment("PLAN")
                comment["body"] = body or comment["body"] + "\nextra"
                self.holds("malformed")

    def test_repeated_footer_and_crlf_are_harmless(self):
        comment = self.comment("PLAN")
        comment["body"] = (comment["body"] + gp.FOOTER).replace("\n", "\r\n")
        self.check()


class Markup(unittest.TestCase):
    def page(self, body, path=COURSE):
        heading = gp.PAGES[path]["heading"]
        return gp.read_page(path, f"<body><h1>{heading}</h1>{body}</body>")

    def test_split_price_is_read(self):
        for body in (
            "$<!-- -->29<!-- --> AUD",
            "$<b>29</b> <small>AUD</small>",
            "<div>$29</div><div>AUD</div>",
            "<svg><path d='x'/></svg>$29&nbsp;AUD",
        ):
            with self.subTest(body):
                self.assertEqual(self.page(body)["price"], "$29 AUD")

    def test_membership_option_is_allowed_on_courses(self):
        for option in ("$795/yr", "$795 / year", "$795 AUD / year", "$<b>795</b>/yr"):
            with self.subTest(option):
                seen = self.page(f"<p>$29 AUD</p><p>{option} membership</p><p>$29</p>")
                self.assertEqual(seen["amounts"], ["$29", "$795"])

    def test_conflicting_amounts(self):
        for body in (
            "$39 AUD",
            "$1,795.00 / year",
            "$29.50",
            "$795 AUD",
            "$795 / month",
            "$795 / yearly",
            "$29 / month",
            "$29 AUD per month",
        ):
            with self.subTest(body), self.assertRaisesRegex(gp.Hold, "conflicting"):
                self.page(f"<p>$29 AUD</p><p>{body}</p>")
        for body in ("$695 / year", "$29 AUD", "$795 / month"):
            with self.subTest(body), self.assertRaisesRegex(gp.Hold, "conflicting"):
                self.page(f"<p>$795 / year</p><p>{body}</p>", "/membership/enrol")

    def test_price_suffix(self):
        for path, good, bad in (
            (COURSE, ("$29 AUD", "$29 AUD.", "$29 AUD, GST included"), "$29 AUD"),
            (
                "/membership/enrol",
                ("$795 / year", "$795/year", "Start \u2014 $795 / year."),
                "$795 / year",
            ),
        ):
            for body in good:
                with self.subTest(body):
                    self.page(body, path)
            for suffix in ("IT", "ly", "s", "1", "_x", "-long", " / month", " per day"):
                with self.subTest(bad + suffix), self.assertRaises(gp.Hold):
                    self.page(bad + suffix, path)

    def test_price_must_be_visible_and_exact(self):
        for body in (
            "",
            "$290 AUD",
            "$29.50 AUD",
            "$2,929 AUD",
            "$29",
            "<script>$29 AUD</script>",
            "<!-- $29 AUD -->",
            '<meta content="$29 AUD">',
            "<template>$29 AUD</template>",
            "<del>$29 AUD</del>",
            "<div hidden><p>$29 AUD</p></div>",
            "<div hidden/>$29 AUD",
            '<p aria-hidden="true">$29 AUD</p>',
            '<p style="display: none">$29 AUD</p>',
        ):
            with self.subTest(body), self.assertRaises(gp.Hold):
                self.page(body)

    def test_details_and_opacity(self):
        for body in (
            "<details><summary>Price</summary>$29 AUD</details>",
            "<details><summary>Price</summary><p>$29 AUD</p></details>",
            "<details><p>$29 AUD</p></details>",
            "<details><summary>A</summary><summary>$29 AUD</summary></details>",
            "<details><details open>$29 AUD</details></details>",
            "<div hidden><details><summary>$29 AUD</summary></details></div>",
            '<p style="opacity:0">$29 AUD</p>',
            '<p style="color: red; OPACITY : 0.0 !important;"><b>$29 AUD</b></p>',
            '<p style="opacity:0%">$29 AUD</p>',
            '<p style="opacity:.0">$29 AUD</p>',
        ):
            with self.subTest(body), self.assertRaisesRegex(gp.Hold, "visibly show"):
                self.page(body)
        for body in (
            "<details open><summary>Price</summary><p>$29 AUD</p></details>",
            "<details><summary>$29 AUD</summary>More</details>",
            "<details><summary>Price</summary>$99 AUD</details>$29 AUD",
            '<p style="opacity:0.5">$29 AUD</p>',
            '<p style="opacity:1">$29 AUD</p>',
            '<p style="opacity:0">$99 AUD</p>$29 AUD',
        ):
            with self.subTest(body):
                self.assertEqual(self.page(body)["amounts"], ["$29"])

    def test_heading(self):
        want = gp.PAGES[COURSE]["heading"]
        for html in (
            f"<title>{want}</title>$29 AUD",
            f"<h2>{want}</h2>$29 AUD",
            f"<h1>{want} II</h1>$29 AUD",
            f"<h1 hidden>{want}</h1>$29 AUD",
            f"<h1>{want}</h1><h1>Other</h1>$29 AUD",
        ):
            with self.subTest(html), self.assertRaisesRegex(gp.Hold, "h1 was"):
                gp.read_page(COURSE, html)

    def test_link(self):
        self.page('<a href="/membership/enrol">Join</a>', "/pathway")
        for body in (
            '<a href="/membership">Join</a>',
            '<a href="https://example.com/membership/enrol">Join</a>',
            '<a href="/membership/enrol" hidden>Join</a>',
            '<a href="/membership/enrol"></a>',
        ):
            with self.subTest(body), self.assertRaises(gp.Hold):
                self.page(body, "/pathway")

    def test_health(self):
        good = {**gp.healthy(SHA), "build": {"commit": SHA}}
        for change in (
            {"status": "degraded"},
            {"environment": "preview"},
            {"build": {"commit": "b" * 40}},
            {"build": None},
        ):
            site = mock.Mock(get=lambda path: json.dumps({**good, **change}))
            with self.subTest(change), self.assertRaises(gp.Hold):
                gp.read_health(site, SHA)
        site = mock.Mock(get=lambda path: json.dumps(good))
        self.assertEqual(gp.read_health(site, SHA), gp.healthy(SHA))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append((self.path, dict(self.headers)))
        code, body, length = self.server.reply
        self.send_response(code)
        self.send_header("Location", "/membership/enrol")
        self.send_header("Set-Cookie", "a=b")
        self.send_header("Content-Length", str(length or len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class SiteClient(unittest.TestCase):
    """The real client against a server on this machine only."""

    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.requests = []
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        local = f"http://127.0.0.1:{self.server.server_port}"
        opener = urllib.request.build_opener(
            gp.NoRedirect, urllib.request.ProxyHandler({})
        )

        class Local:
            def open(self, request, timeout):
                request.full_url = request.full_url.replace(gp.SITE, local)
                return opener.open(request, timeout=timeout)

        self.site = gp.Site(Local())

    def test_ok_and_anonymous(self):
        self.server.reply = (200, "caf\u00e9".encode(), None)
        for _ in range(2):
            self.assertEqual(self.site.get("/pathway"), "caf\u00e9")
        for _, headers in self.server.requests:
            self.assertFalse({"Cookie", "Authorization"} & set(headers))

    def test_redirects_and_errors_hold(self):
        for code in (301, 302, 307, 308, 404, 429, 500, 204):
            with self.subTest(code):
                self.server.reply = (code, b"", None)
                self.server.requests.clear()
                with self.assertRaisesRegex(gp.Hold, f"HTTP {code}"):
                    self.site.get("/pathway")
                self.assertEqual(len(self.server.requests), 1)

    def test_short_body_holds(self):
        self.server.reply = (200, b"half", 100)
        with self.assertRaisesRegex(gp.Hold, "cut short"):
            self.site.get("/pathway")

    def test_large_body_holds(self):
        self.server.reply = (200, b"x" * 100, None)
        with mock.patch.object(gp, "MAX_BYTES", 10):
            with self.assertRaisesRegex(gp.Hold, "too large"):
                self.site.get("/pathway")

    def test_timeout_holds(self):
        slow = gp.Site(mock.Mock(open=mock.Mock(side_effect=TimeoutError)))
        with self.assertRaisesRegex(gp.Hold, "TimeoutError"):
            slow.get("/pathway")

    def test_only_listed_paths(self):
        for path in ("/", "/checkout", "//example.com", "/pathway?x=1", "@example.com"):
            with self.subTest(path), self.assertRaisesRegex(gp.Hold, "fixed list"):
                self.site.get(path)
        self.assertEqual(self.server.requests, [])

    def test_default_client_never_redirects(self):
        handlers = [
            h
            for h in gp.Site().opener.handlers
            if isinstance(h, urllib.request.HTTPRedirectHandler)
        ]
        self.assertEqual([type(h) for h in handlers], [gp.NoRedirect])
        self.assertTrue(gp.SITE.startswith("https://"))


class GitHub(unittest.TestCase):
    def issue(self, *replies):
        self.calls = []
        replies = iter(replies)

        def run(args, **kwargs):
            self.calls.append((args, kwargs))
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            if isinstance(reply, str):
                return subprocess.CompletedProcess(args, 1, "", reply)
            return subprocess.CompletedProcess(args, 0, json.dumps(reply), "")

        return gp.GitHubIssue(run)

    def raw(self, number):
        stamp = "2026-12-27T00:00:00Z"
        return {
            "id": number,
            "user": {"login": gp.AUTHOR},
            "created_at": stamp,
            "updated_at": stamp,
            "body": "x",
        }

    def test_reads_every_page(self):
        issue = self.issue([self.raw(i) for i in range(100)], [self.raw(100)])
        self.assertEqual(len(issue.list()), 101)
        self.assertIn("page=2", self.calls[1][0][-1])

    def test_body_goes_through_stdin(self):
        body = "$(touch x); `id` \" ' \n--method DELETE"
        self.issue({"id": 1}).post(body)
        args, kwargs = self.calls[0]
        self.assertEqual(
            args, ["gh", "api", "--method", "POST", gp.COMMENTS, "--input", "-"]
        )
        self.assertEqual(json.loads(kwargs["input"]), {"body": body})
        self.assertNotIn("shell", kwargs)

    def test_failures_are_retryable_and_hide_output(self):
        for reply in (
            "secret detail (HTTP 502)",
            "secret detail",
            subprocess.TimeoutExpired("gh", 1),
            FileNotFoundError(),
            [{"id": 1}],
        ):
            with self.subTest(reply), self.assertRaises(gp.TransportError) as caught:
                self.issue(reply).list()
            self.assertNotIn("secret", str(caught.exception))

    def test_public_or_unreadable_repository_holds(self):
        self.issue({"private": True}).preflight()
        for reply in ({"private": False}, {}, [], "HTTP 404"):
            with self.subTest(reply), self.assertRaises(gp.Hold):
                self.issue(reply).preflight()


class CommandLine(unittest.TestCase):
    ARGS = ["worker", "--role", "plan", "--run", "GP876-T1", "--sha", SHA]

    def main(self, *args, env=None):
        out = io.StringIO()
        online = AssertionError("went online")
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(io.StringIO()),
            mock.patch("subprocess.run", side_effect=online),
            mock.patch("socket.create_connection", side_effect=online),
        ):
            code = gp.main(args, env or {})
        return code, json.loads(out.getvalue())

    def test_default_is_simulation(self):
        code, output = self.main()
        self.assertEqual((code, output["mode"][:10]), (0, "simulation"))
        self.assertEqual(output["final"]["result"], "FINAL PASS")

    def test_worker_is_offline_without_opt_in(self):
        code, output = self.main(*self.ARGS, "--session", SESSION)
        self.assertEqual((code, output["mode"]), (0, "offline preview, nothing sent"))

    def test_session_comes_from_shell(self):
        env = {"CLAUDE_CODE_REMOTE_SESSION_ID": "cse_TESTONLY1"}
        self.assertEqual(self.main(*self.ARGS, env=env)[1]["session"], SESSION)
        with self.assertRaises(SystemExit):
            self.main(*self.ARGS, "--session", SESSION + "X", env=env)

    def test_bad_input_is_refused(self):
        for extra in (
            [],
            ["--session", "https://example.com/session_TESTONLY1"],
            ["--session", SESSION, "--sha", "main"],
            ["--session", SESSION, "--run", "GP876-T1; id"],
            ["--session", SESSION, "--run", "GP876-T1\n"],
            ["--session", SESSION, "--timeout", "99999"],
            ["--session", SESSION, "--poll", "0"],
            ["--session", SESSION, "--role", "admin"],
        ):
            with self.subTest(extra), self.assertRaises(SystemExit):
                self.main(*self.ARGS, *extra)

    def test_verify_needs_run_and_revision_only(self):
        for args in (
            ["--verify-run", "GP876-T1"],
            ["--sha", SHA],
            ["--verify-run", "bad id", "--sha", SHA],
            ["--verify-run", "GP876-T1", "--sha", SHA, *self.ARGS, "--session", SESSION],
            ["--verify-run", "GP876-T1", "--sha", SHA, "simulate"],
        ):
            with self.subTest(args), self.assertRaises(SystemExit):
                self.main(*args)

    def test_live_worker_uses_injected_edges(self):
        clock = gp.FastClock()
        board = gp.MemoryIssue(clock)
        board.preflight = lambda: None
        out = io.StringIO()
        with (
            mock.patch.object(gp, "GitHubIssue", return_value=board),
            mock.patch.object(gp, "Site", return_value=gp.SyntheticSite("b" * 40)),
            contextlib.redirect_stdout(out),
        ):
            code = gp.main([*self.ARGS, "--session", SESSION, "--live-report"], {})
        result = json.loads(out.getvalue())
        self.assertEqual((code, result["result"]), (1, "HOLD"))
        self.assertIn("health was", result["reason"])


if __name__ == "__main__":
    unittest.main()
