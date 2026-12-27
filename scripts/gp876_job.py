"""One GP876 role from start to finish: run the worker, record its EXIT, check the run.

Runs gp876_runner.py as a separate process, then posts through the REST API only.
Any doubt is a HOLD. See docs/GP876_RUNNER.md. This never approves or deploys.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

if __package__:
    from scripts import gp876_runner as gp
else:
    import gp876_runner as gp

RUNNER = os.path.abspath(gp.__file__)
GRACE = 300  # seconds past its own timeout before a stuck worker is killed
EXITS = {role: "EXIT " + role for role in gp.WORKERS}
FINAL = "FINAL-CHECK"


def blob_id(path):
    with open(path, "rb") as file:
        data = file.read()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


# Git blob IDs, read once at startup. Every record carries them, so four shells
# on different code cannot mix.
VERSIONS = {"runner": blob_id(RUNNER), "job": blob_id(os.path.abspath(__file__))}


# EXIT and FINAL-CHECK comments. The runner ignores both unless they say HOLD.


def render(record):
    title = f"{record['stage'].split()[0]} {record['run']}"
    if record["stage"] != FINAL:
        title += f" {record['role']}"
    return f"{title}\n\n```json\n{json.dumps(record, indent=1)}\n```{gp.FOOTER}"


def parse(body):
    """Accept only a body this module would have written."""
    match = re.fullmatch(r"[^`]+\n\n```json\n(.*)\n```", gp.clean(body), re.S)
    record = json.loads(match[1]) if match else None
    if type(record) is not dict or gp.clean(render(record)) != gp.clean(body):
        raise ValueError("not a job record")
    return record


def is_record(body, run):
    """Does the first line name this run with EXIT or FINAL-CHECK?"""
    first = next((line for line in body.splitlines() if line.strip()), "")
    found = [word.upper() for word in gp.words(first)]
    return run in found and ("EXIT" in found or FINAL in "-".join(found))


def build(stage, found, run, sha, time):
    """The only acceptable record for this stage, given what is on the issue."""
    role = "live" if stage == FINAL else stage.split()[1]
    if stage == FINAL:
        needs = [*gp.NEEDS, *EXITS.values()]
    else:
        needs = [gp.READY[role], *gp.WORKERS[role]]
    for need in needs:
        if need not in found:
            raise gp.Hold(f"{stage} came before {need}")
    record = {
        "stage": stage,
        "run": run,
        "role": role,
        "sha": sha,
        "session": found[gp.READY[role]][1]["session"],
        **VERSIONS,
        "receipts": {n: found[n][0]["id"] for n in needs if n in gp.NEEDS},
    }
    if stage == FINAL:
        record["exits"] = {r: found[e][0]["id"] for r, e in EXITS.items()}
        record["result"] = "FINAL PASS"
        record["timing"] = gp.timing({n: found[n] for n in gp.NEEDS})
    else:
        record.update(exit_status=0, result="PROVISIONAL PASS")
    record["time"] = time
    return record


def check_records(comments, found, run, sha, now):
    """Add every EXIT and FINAL-CHECK to found, or HOLD if one is not exact."""
    found = dict(found)
    for comment in sorted(comments, key=lambda c: c["id"]):
        if not is_record(comment["body"], run):
            continue
        label = f"comment {comment['id']}"
        if comment["author"] != gp.AUTHOR:
            raise gp.Hold(f"{label} has the wrong author")
        if comment["created_at"] != comment["updated_at"]:
            raise gp.Hold(f"{label} was edited")
        try:
            record = parse(comment["body"])
            stage, time = record["stage"], gp.seconds(record["time"])
            if stage != FINAL and stage not in EXITS.values():
                raise ValueError("unknown stage")
        except (KeyError, TypeError, ValueError, AttributeError):
            raise gp.Hold(f"{label} is malformed") from None
        label = f"{stage} {label}"
        if stage in found:
            raise gp.Hold(f"{label} is a duplicate")
        want = build(stage, found, run, sha, record["time"])
        for field in sorted(want.keys() | record.keys()):
            same = [json.dumps(r.get(field), sort_keys=True) for r in (want, record)]
            if same[0] != same[1] or (field in want) != (field in record):
                raise gp.Hold(f"{label} has the wrong {field}")

        gates = [*record["receipts"].values(), *record.get("exits", {}).values()]
        gate = max((c for c, _ in found.values() if c["id"] in gates), key=by_id)
        created, opened = (gp.seconds(c["created_at"]) for c in (comment, gate))
        if comment["id"] < gate["id"] or created < opened:
            raise gp.Hold(f"{label} came before its last receipt")
        if not now - gp.MAX_AGE <= created <= now + gp.SKEW:
            raise gp.Hold(f"{label} is stale or future dated")
        if not opened - gp.SKEW <= time <= created + gp.SKEW:
            raise gp.Hold(f"{label} has times out of order")
        if created - time > gp.MAX_POST_DELAY:
            raise gp.Hold(f"{label} was posted too late")
        found[stage] = (comment, record)
    return found


def by_id(comment):
    return comment["id"]


# Job


class PrivateIssue(gp.GitHubIssue):
    """Confirms the repository is private before every post, not only at the start."""

    def __init__(self, run=None, clock=gp.Clock):
        super().__init__(run)
        self.clock = clock

    def preflight(self):
        for attempt in range(gp.READ_ATTEMPTS):
            if attempt:
                self.clock.sleep(gp.SKEW)
            try:
                private = self.call(gp.REPO)["private"]
            except (gp.TransportError, KeyError, TypeError):
                continue
            if private is not True:
                raise gp.Hold("the repository is not private")
            return
        raise gp.Hold("could not confirm the repository is private")

    def post(self, body):
        self.preflight()
        super().post(body)


class Job(gp.Worker):
    """What follows a worker's exit. Reads, waits and HOLDs as the worker does."""

    def finish(self, output, exited):
        self.stage = gp.WORKERS[self.role][-1]  # named in any HOLD notice
        self.start = self.clock.time()
        self.deadline = self.start + self.timeout
        result = {}
        try:
            self.confirm_worker(output)
            self.announce(EXITS[self.role], exited)
            result["result"] = "EXIT RECORDED"
            if self.role == "live":
                result["timing"] = self.final_check()
                result["result"] = "FINAL PASS"
        except Exception as error:
            result.update(result="HOLD", reason=reason_for(error))
            result["hold_posted"] = self.report_hold(result["reason"])
        return {**result, "comments": self.posted}

    def confirm_worker(self, output):
        """The worker's own report must match unedited receipts on the issue."""
        try:
            claim = json.loads(output)
            receipts = claim["receipts"]
        except (KeyError, TypeError, ValueError):
            raise gp.Hold("the worker's report could not be read") from None
        want = {"mode": "live", "run": self.run_id, "role": self.role}
        want.update(sha=self.sha, result="PROVISIONAL PASS")
        for field, value in want.items():
            if claim.get(field) != value:
                raise gp.Hold(f"the worker's report has the wrong {field}")
        found = self.read()
        stages = [gp.READY[self.role], *gp.WORKERS[self.role]]
        if any(stage not in found for stage in stages):
            raise gp.Hold("a receipt the worker reported is missing")
        if receipts != {stage: found[stage][0]["id"] for stage in stages}:
            raise gp.Hold("the worker's report has the wrong receipts")
        if any(found[stage][1]["session"] != self.session for stage in stages):
            raise gp.Hold("the receipts are from another session")

    def snapshot(self):
        """Validate receipts and records. Notice any that change or vanish."""
        comments = {c["id"]: c for c in self.board.list()}
        for key, comment in self.seen.items():
            if comments.get(key) != comment:
                raise gp.Hold(f"comment {key} was changed or removed")
        found = gp.check_run(
            comments.values(), self.run_id, self.sha, self.clock.time()
        )
        found = check_records(
            comments.values(), found, self.run_id, self.sha, self.clock.time()
        )
        self.seen = {comment["id"]: comment for comment, _ in found.values()}
        return found

    def announce(self, stage, time):
        """Post exactly once, then only read. A record never seen is a HOLD."""
        found = self.read()
        if stage in found:
            raise gp.Hold(f"{stage} already exists. Use a new run ID")
        if self.clock.time() >= self.deadline:
            raise gp.Hold("timed out")
        record = build(stage, found, self.run_id, self.sha, gp.iso(time))
        failure = "no error"
        try:
            self.board.post(render(record))
        except gp.TransportError as error:
            failure = str(error)  # it may still have arrived, so only look for it
        for _ in range(gp.CONFIRM_READS):
            found = self.read()
            if stage in found:
                if found[stage][1] != record:
                    raise gp.Hold(f"{stage} was posted by another job")
                self.posted[stage] = found[stage][0]["id"]
                return
            if self.clock.time() >= self.deadline:
                break
            self.pause()
        raise gp.Hold(f"could not confirm {stage} (post: {failure})")

    def final_check(self):
        found = self.wait(list(EXITS.values()))
        final = gp.verify_run(self.board, self.run_id, self.sha, self.clock)
        if final["result"] != "FINAL PASS":
            raise gp.Hold("final check: " + final["reason"])
        if final["receipts"] != {n: found[n][0]["id"] for n in gp.NEEDS}:
            raise gp.Hold("receipts changed before the final check")
        self.announce(FINAL, self.clock.time())  # rereads everything first
        return final["timing"]


def reason_for(error):
    return str(error) if isinstance(error, gp.Hold) else type(error).__name__


def worker_command(role, run, sha, session, timeout, poll):
    command = [sys.executable, "-B", RUNNER, "worker", "--role", role, "--run", run]
    command += ["--sha", sha, "--session", session, "--timeout", str(timeout)]
    return [*command, "--poll", str(poll), "--live-report"]


def run_job(job, worker_timeout, start=None):
    """Run the worker once. Only exit status 0 can lead to an EXIT comment."""
    result = {"run": job.run_id, "role": job.role, "sha": job.sha}
    command = worker_command(
        job.role, job.run_id, job.sha, job.session, worker_timeout, job.poll
    )
    try:
        job.board.preflight()
        done = (start or subprocess.run)(
            command, stdout=subprocess.PIPE, text=True, timeout=worker_timeout + GRACE
        )
        exited = job.clock.time()
        result["worker_exit"] = done.returncode
        result["worker"] = done.stdout
        if done.returncode != 0:
            raise gp.Hold(f"the worker exited {done.returncode}")
    except Exception as error:
        # Post nothing. A worker reports its own HOLD.
        return {**result, "result": "HOLD", "reason": reason_for(error)}
    return {**result, **job.finish(done.stdout, exited)}


def main(argv=None, env=os.environ):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    run_id = gp.matches(r"GP876-[A-Z0-9-]{0,23}[A-Z0-9]", "run ID")
    parser.add_argument("--role", required=True, choices=list(gp.WORKERS))
    parser.add_argument("--run", required=True, type=run_id)
    parser.add_argument(
        "--sha", required=True, type=gp.matches(r"[0-9a-f]{40}", "revision")
    )
    parser.add_argument("--timeout", type=gp.between(30, 1800), default=900)
    parser.add_argument("--poll", type=gp.between(2, 60), default=5)
    parser.add_argument(
        "--wait",
        type=gp.between(30, 900),
        default=300,
        help="limit for everything after the worker exits (default 300)",
    )
    parser.add_argument(
        "--live-report",
        action="store_true",
        help="read carsi.com.au and post to private issue 1",
    )
    args = parser.parse_args(argv)
    own = env.get("CLAUDE_CODE_REMOTE_SESSION_ID", "")
    session = gp.SESSION_URL + own.replace("cse_", "session_", 1)
    if not gp.valid_session(session):
        parser.error("this must run in a Claude Code cloud session")
    if not args.live_report:
        preview = {"mode": "offline preview, nothing started or sent"}
        preview.update(role=args.role, run=args.run, sha=args.sha, session=session)
        preview.update(VERSIONS)
        print(json.dumps(preview, indent=1))
        return 0
    job = Job(
        args.role,
        args.run,
        args.sha,
        session,
        PrivateIssue(),
        None,  # only the worker process reads the site
        timeout=args.wait,
        poll=args.poll,
    )
    result = run_job(job, args.timeout)
    print(result.pop("worker", "").rstrip())
    print(json.dumps({"mode": "live job", **result}, indent=1))
    return 1 if result["result"] == "HOLD" else 0


if __name__ == "__main__":
    sys.exit(main())
