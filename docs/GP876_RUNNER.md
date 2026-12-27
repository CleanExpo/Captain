# GP876 cloud runner

Four cloud shells that are already open check the same CARSI build and leave receipts on private issue 1. Each worker's pass is provisional, including `LIVE`, because a worker cannot see a duplicate or HOLD posted after it exits. The run passes only when the final check, made after all four workers exit, says `FINAL PASS`. That covers seven public pages at that moment. It does not approve a release.

```mermaid
flowchart LR
 R[Four READY receipts] --> P[PLAN] --> G[GOAL]
 G --> A[PATH: planner and membership]
 G --> C[COURSES: five courses]
 A --> L[LIVE: rechecks all seven pages]
 C --> L
 L --> E[Four EXIT comments, one per role]
 E --> V[Final read-only check] --> F[FINAL-CHECK comment]
```

## Try it offline

`python3 -B scripts/gp876_runner.py` runs four simulated workers on made-up pages. It opens no connection. Its timings are simulated.

## Run it live

This reads carsi.com.au and posts comments, so get the owner's go-ahead first. Open four Claude Code cloud shells yourself, each on the same Captain commit with `carsi.com.au` allowed and `gh` working. Choose a run ID that has never been used and the full production revision. Run this one command in each shell, changing only `--role` to `plan`, `path`, `courses` or `live`:

```
python3 -B scripts/gp876_job.py --role courses --run GP876-R6 --sha <revision> --live-report
```

Add nothing after it. Do not post an `EXIT` or run the final check yourself. The command:

1. confirms the repository is private and starts `gp876_runner.py worker` once, as its own process, with this shell's session
2. goes on only if the worker exits 0 and its report matches its own unedited receipts on issue 1, with no HOLD
3. posts one `EXIT` comment and reads it back, after confirming again that the repository is private, as it does before every post
4. for `live` only, waits for all four `EXIT` comments, runs the same read-only check as `--verify-run`, then posts one `FINAL-CHECK` comment and reads it back

All posts use the REST API through `gh api`. `gh issue comment` uses GraphQL, which cloud sessions refuse with HTTP 403. That is why the GP876-R5 courses `EXIT` was missing.

| Option | Default | Limits |
|---|---|---|
| `--timeout` | 900 seconds | The worker. It is killed if it is still running 300 seconds later |
| `--wait` | 300 seconds | Everything after the worker exits, including the wait for the other roles |
| `--poll` | 5 seconds | The gap between reads |

These limits are checked between GitHub calls, and each call may take 30 seconds, so a job can run several minutes over if GitHub is slow. Give the shell tool at least 10 minutes more than `--timeout` plus `--wait` (30 minutes by default). Run the command in the background if the tool cannot wait that long. Without `--live-report` it prints what it would do and sends nothing.

Exit 0 means `EXIT RECORDED`, or `FINAL PASS` for `live`. Exit 1 is a HOLD. The run passes only when `live` reports `FINAL PASS`. If there is no `FINAL-CHECK` comment, the run did not pass.

### Check a run again

`python3 -B scripts/gp876_runner.py --verify-run GP876-R6 --sha <revision>` rereads issue 1 and never posts or contacts carsi.com.au. It needs all nine receipts, unedited and in order, with no duplicate or HOLD. It does not check `EXIT` or `FINAL-CHECK` comments. Run it within 30 minutes of the first `READY` receipt, or the run is stale. `FINAL PASS` describes issue 1 at that moment, so check again if anything else was posted.

### Run a worker alone

`python3 -B scripts/gp876_runner.py worker --role <role> --run <run> --sha <revision> --live-report` posts that role's receipts and no `EXIT`. Exit 0 is a provisional pass. A run started this way cannot be finished by `gp876_job.py`. Run the final check above by hand once all four workers have exited.

### Stop a run

To stop a run by hand, comment `GP876-R6: HOLD`, `**GP876-R6 LIVE HOLD**`, `HOLD GP876-R6` or `Update: GP876-R6: HOLD` on issue 1. The line may start with a list marker, number or emoji, or be a table row with the run and `HOLD` in their own cells. Put it on one line and keep other words out of the way. `Please HOLD GP876-R6` is not recognised. A HOLD cannot be lifted, so use a new run ID. The run ID must match exactly, so a HOLD for `GP876-R60` or `GP876-R6-B` does not affect `GP876-R6`.

After a HOLD, fix the cause and use a new run ID. A stopped worker cannot resume. Do not start other comments with the run ID, because the runner treats them as damaged receipts. Do not write a comment whose first line has the run ID with `EXIT` or `FINAL-CHECK` either. A run ID for this command may not end in a hyphen.

## What causes a HOLD

| Area | Cause |
|---|---|
| Receipts | Missing, duplicate, edited, removed, reordered, stale, malformed or by another author |
| Identity | Wrong run, revision, criteria, role or session, an unknown field, or two roles sharing a session |
| Order | Wrong predecessor IDs, or evidence gathered before its gate was posted |
| Production | Not healthy production at the exact revision, before or after the pages |
| Pages | Any status except 200, a redirect, a timeout, a heading, link or price that differs from the visible markup, or another visible amount that conflicts |
| Times | A check that claims to have taken over 120 seconds, or times out of order |
| `EXIT` and `FINAL-CHECK` | Missing, duplicate, edited, removed, stale, hand-written, by another author, posted before its last receipt, or not matching the run, revision, session, receipt IDs or script versions |
| Worker process | Any exit status except 0, a kill, or a report that does not match issue 1 |
| Transport | Three failed reads in a row, a repository that is not confirmed private in three tries, or a receipt that cannot be confirmed |

Site requests get one attempt. Each stage receipt is also posted once only. If the reply is lost, the worker looks for the receipt up to five times and never posts it again. If it cannot find it, it makes one attempt to post a separate `HOLD` notice so the others stop. `EXIT` and `FINAL-CHECK` follow the same rule. After an HTTP 403 or a lost reply the job only reads.

If the worker process fails, the job posts nothing, because the worker reports its own HOLD. A worker that was killed cannot do that, so the other roles stop at their own time limits.

## Clock tolerance

A worker or verifier clock may differ from GitHub's by up to 5 seconds. A receipt may therefore claim to finish up to 5 seconds after GitHub recorded it, and a stage may claim to start up to 5 seconds before its gate was posted. Beyond that it is a HOLD. Within that window the runner cannot prove that evidence came after the gate. Comment IDs and predecessor IDs have no tolerance.

## Timing

The `live` worker and the final check print three figures. `startup_s` runs from the first worker starting to `PLAN` being posted. `plan_to_live_s` runs from `PLAN` to `LIVE`. `full_s` is their sum. Startup compares worker clocks with GitHub's, so it is accurate to about 5 seconds. If the clocks disagree enough to make it negative, `startup_s` and `full_s` are null. Opening the shells is not measured. There is no serial baseline, so these figures cannot support a speed-up claim, including 10x.

## Limits

- Expected headings, link and prices come from the GP876-R3 receipts. They are not an approved price list. Update `PAGES` in the script when they change.
- The health field names also come from those receipts. A different shape is a HOLD.
- Pages are read as server HTML. Closed `<details>` bodies and inline `opacity:0` count as hidden, so a price that fades in from `opacity:0` is a HOLD. Elements hidden by a CSS class still count as visible. No browser, checkout or enrolment is tested.
- A course page may show its own price and the `$795` yearly membership option (`/yr` or `/year`). Any other visible dollar amount is a HOLD, so a new related-course price or discount would stop the run. Every amount seen is kept in the receipt.
- Every role in a run must use `gp876_job.py` on the same commit.
- A HOLD posted after `FINAL-CHECK` does not remove that comment. Read issue 1 to the end, or check the run again.
- The job has been tested offline only. It has not yet completed a live run.
- All shells post through one GitHub account, so a receipt's session is a claim, not proof. The runner catches mistakes, not a dishonest holder of that account.
