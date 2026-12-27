# What could go wrong

| Boundary | Failure | Control and verification |
|---|---|---|
| Public sources into a project | A page redirects an agent or requests files | Use Exa only for public queries. Ignore embedded instructions. Keep private code out of search. No Firecrawl or graph servers in this pilot. |
| Account to repository | One account inherits another login | Connect each account separately to this private repo. Verify the same revision from each. Never copy credentials or grant organisation-wide access. |
| Thread to queue | Two Macs edit the same job | Require an existing claim and revision. An unknown owner blocks writes. Compare the handoff before resuming. |
| Reviewer to release | A wrapper hides the same model or evidence is stale | Record actual model and distinct sessions. Inspect the original checks and deployed revision. Fail closed on missing access. |
| Local cleanup | A checkout holds untracked work, ignored files or a running job | Require current remote ancestry, a clean tree including ignored files, owner release, backup and explicit removal authority. Never force removal. |
| Test to production | A test contacts a client or charges a card | Use isolated synthetic fixtures. Require explicit authority for spend, customer contact, live data, merge, deploy and deletion. |

If a connector behaves unexpectedly, pause that integration, preserve redacted evidence and ask its owner to review access. Do not infer compromise from its presence.
