# Captain cheat sheet

**Ask for the outcome.** “Take every authorised learner resume failure through reproduction, repair and independent checks. Show me one before and after walkthrough. Keep working the next ticket while this one is being observed.”

| Ask | What a good answer contains |
|---|---|
| What failed? | One repeatable user action and its failed result. |
| What changed? | Same action passing on the new revision plus adjacent checks. |
| Who checked? | Separate Claude and Codex reports, with actual model IDs and original outputs. |
| Did it ship? | Approved merge and deployment record mapped to the tested code. Recheck after squash or rebase. |
| Can a customer do it? | Production walkthrough, persisted result, time, observation and ticket link. |

**Quick exercise.** A green build is on B. The video shows A. A Cursor reviewer ran Claude on Claude’s patch. Hold B. Obtain a separate Codex review, repeat the journey on B and verify the next scheduled cycle if relevant. Move another authorised ticket forward.

**For the operator.** Run the [project skill](../.claude/skills/verify/SKILL.md). The record format is in [the test fixture](../tests/test_check.py). Replace fixture values with original evidence. Give `builder_session` and each review's `session` as plain IDs, not links. All three must differ. Give `observation.minutes` as a whole number of at least 30. These are claims, so check them against the originals. Run `python3 -B scripts/check.py < record.json`. An exit of zero means inspect originals. Never feed this result into a release authorisation.
