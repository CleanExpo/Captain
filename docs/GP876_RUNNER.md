# GP876 cloud runner

Four cloud shells that are already open check the same CARSI build and leave receipts on private issue 1. Each worker's pass is provisional, including `LIVE`, because a worker cannot see a duplicate or HOLD posted after it exits. The run passes only when the final `--verify-run` check says `FINAL PASS`. That covers seven public pages at that moment. It does not approve a release.

```mermaid
flowchart LR
 R[Four READY receipts] --> P[PLAN] --> G[GOAL]
 G --> A[PATH: planner and membership]
 G --> C[COURSES: five courses]
 A --> L[LIVE: rechecks all seven pages]
 C --> L
 L --> V[Final read-only check after all workers exit]
```

## Try it offline

`python3 -B scripts/gp876_runner.py` runs four simulated workers on made-up pages. It opens no connection. Its timings are simulated.

## Run it live

This reads carsi.com.au and posts comments, so get the owner's go-ahead first. Open four shells yourself, each on the same Captain commit with `carsi.com.au` allowed and `gh` working. Choose a run ID that has never been used and the full production revision. Start one role in each shell:

```
python3 -B scripts/gp876_runner.py worker --role plan    --run GP876-R4 --sha <revision> --live-report
python3 -B scripts/gp876_runner.py worker --role path    --run GP876-R4 --sha <revision> --live-report
python3 -B scripts/gp876_runner.py worker --role courses --run GP876-R4 --sha <revision> --live-report
python3 -B scripts/gp876_runner.py worker --role live    --run GP876-R4 --sha <revision> --live-report
```

Without `--live-report` a worker prints what it would do and sends nothing. The session URL comes from the shell. Pass `--session` only where the shell does not provide it. `--timeout` (default 900 seconds) limits the whole worker and `--poll` (default 5) sets the gap between reads. Exit 0 is a provisional pass and exit 1 is a HOLD.

When all four workers have exited, run the final check once from any one shell:

```
python3 -B scripts/gp876_runner.py --verify-run GP876-R4 --sha <revision>
```

It rereads issue 1 and never posts or contacts carsi.com.au. It needs all nine receipts, unedited and in order, with no duplicate or HOLD. Run it within 30 minutes of the first `READY` receipt, or the run is stale. `FINAL PASS` describes issue 1 at that moment. Check again if a worker was still running or anything else was posted.

To stop a run by hand, comment `GP876-R4: HOLD`, `**GP876-R4 LIVE HOLD**`, `HOLD GP876-R4` or `Update: GP876-R4: HOLD` on issue 1. The line may start with a list marker, number or emoji, or be a table row with the run and `HOLD` in their own cells. Put it on one line and keep other words out of the way. `Please HOLD GP876-R4` is not recognised. A HOLD cannot be lifted, so use a new run ID. The run ID must match exactly, so a HOLD for `GP876-R40` or `GP876-R4-B` does not affect `GP876-R4`.

After a HOLD, fix the cause and use a new run ID. A stopped worker cannot resume. Do not start other comments with the run ID, because the runner treats them as damaged receipts.

## What causes a HOLD

| Area | Cause |
|---|---|
| Receipts | Missing, duplicate, edited, removed, reordered, stale, malformed or by another author |
| Identity | Wrong run, revision, criteria, role or session, an unknown field, or two roles sharing a session |
| Order | Wrong predecessor IDs, or evidence gathered before its gate was posted |
| Production | Not healthy production at the exact revision, before or after the pages |
| Pages | Any status except 200, a redirect, a timeout, a heading, link or price that differs from the visible markup, or another visible amount that conflicts |
| Times | A check that claims to have taken over 120 seconds, or times out of order |
| Transport | Three failed reads in a row, or a receipt that cannot be confirmed |

Site requests get one attempt. Each stage receipt is also posted once only. If the reply is lost, the worker looks for the receipt up to five times and never posts it again. If it cannot find it, it makes one attempt to post a separate `HOLD` notice so the others stop.

## Clock tolerance

A worker or verifier clock may differ from GitHub's by up to 5 seconds. A receipt may therefore claim to finish up to 5 seconds after GitHub recorded it, and a stage may claim to start up to 5 seconds before its gate was posted. Beyond that it is a HOLD. Within that window the runner cannot prove that evidence came after the gate. Comment IDs and predecessor IDs have no tolerance.

## Timing

The `live` worker and the final check print three figures. `startup_s` runs from the first worker starting to `PLAN` being posted. `plan_to_live_s` runs from `PLAN` to `LIVE`. `full_s` is their sum. Startup compares worker clocks with GitHub's, so it is accurate to about 5 seconds. If the clocks disagree enough to make it negative, `startup_s` and `full_s` are null. Opening the shells is not measured. There is no serial baseline, so these figures cannot support a speed-up claim, including 10x.

## Limits

- Expected headings, link and prices come from the GP876-R3 receipts. They are not an approved price list. Update `PAGES` in the script when they change.
- The health field names also come from those receipts. A different shape is a HOLD.
- Pages are read as server HTML. Closed `<details>` bodies and inline `opacity:0` count as hidden, so a price that fades in from `opacity:0` is a HOLD. Elements hidden by a CSS class still count as visible. No browser, checkout or enrolment is tested.
- A course page may show its own price and the `$795` yearly membership option (`/yr` or `/year`). Any other visible dollar amount is a HOLD, so a new related-course price or discount would stop the run. Every amount seen is kept in the receipt.
- All shells post through one GitHub account, so a receipt's session is a claim, not proof. The runner catches mistakes, not a dishonest holder of that account.
