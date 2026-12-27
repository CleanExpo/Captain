---
name: verify
description: Check a Captain delivery claim against original evidence for the deployed revision. Use for a fix, feature, scheduled job or release review.
---
1. Name the user, task, success signal, ticket and exact revision. Record the first failing reproduction for a fix in an isolated copy. Never revert active work. For a feature use an unmet acceptance case.
2. Run the same case after the change, adjacent regressions and the relevant real interface. Web: click through on phone and desktop widths, reload and check persisted state. iOS: boot an available simulator and repeat. Service: use an isolated test container with synthetic records, check the response and read back the saved result. Record missing environments as unknown.
3. Have Claude and Codex review separately from fresh contexts against the same revision. One must be outside the builder family. Neither review may reuse the builder session. Record resolved models, commands, time, outcome and redacted source links. Cursor Auto is unknown.
4. Hold only this item during observation. For a scheduled repair wait for the next automatic cycle and at least 30 minutes. Check its actual output. A future schedule proves nothing. Work the next independent card meanwhile.
5. Run python3 -B scripts/check.py < record.json in Captain. Inspect originals even after exit zero. Verify the release gate, approved merge, deployment identity, production journey and Linear entry. Refresh evidence on revision change. Never approve, publish, spend or merge from this skill.
6. Return one line each for result, proof, unresolved issue and next owner. Record a recurring mistake as a failing case before changing guidance.
