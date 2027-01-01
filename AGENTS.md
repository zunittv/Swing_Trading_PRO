# Repository contribution rules

## Ownership and scope

The Chief Engineer (Chief) is the sole integration owner. Only the Chief may combine candidates, merge, update a shared target or decide release readiness. A job title, branch name or tool permission confers no authority. Obtain the Chief's assignment through an approved channel. Confirm the task, exact base revision, one writer per path, dependencies, acceptance tests, budget and rollback. Verify the latest target and open work before editing. If scope, authority or instructions conflict, preserve the work and block the affected action for resolution.

## Isolated implementation

Every implementer, including the Chief when writing changes, must use a separate, nondeploying branch or an isolated Git worktree on a unique branch or detached revision. Never share a writable checkout, edit a release target directly or disturb another person's work. Inspect the applicable instructions and automation before writing. Preserve stricter safeguards. Start from the verified base, keep a minimal diff and run focused checks after each change. On drift, reverify the baseline, resolve ownership with the Chief and retest in isolation. Never force-push, reset shared history or bypass repository protections.

## Independent review

Require a fresh nonauthor to reproduce the requirements, challenge the exact diff, check regressions and verify the affected user workflow, including documentation. Record separate technical and user-flow PASS, FAIL or BLOCKED verdicts with evidence and limitations. No self-approval. A material correction needs another fresh reviewer. Before integration require both passes on the exact combined candidate, verified authority and an unchanged target. Only the Chief may advance the expected head by fast-forward. Recheck the final result independently before any separately authorized release.

## Preserve recoverable work

Checkpoint each verified milestone and preserve unfinished work before a pause or cleanup. Store the actual allowlisted changes, required base or reproducible reference, tests, results, digests, open issues and rollback in authorized durable storage outside the checkout. Restore into a clean location, compare hashes and rerun critical checks. A checksum, a local branch or a temporary directory alone is insufficient. Keep the original intact until restoration, handoff and cleanup authority are verified. Never discard uncommitted or untracked work.

## Boundaries

Use fictional fixtures. Keep credentials, personal records, private code, internal references and restricted data out of public files, history, test output, logs and artifacts. Inspect the complete staged diff and artifacts before any authorized publication. If exposure is suspected, stop and report privately. Keep MQL5 entirely separate. Never share code, dependencies, data, jobs, artifacts or release paths with it.

These instructions grant no permission to publish, deploy, change access or schedules, spend money, use paid services, change data rights, contact others, enable payments or place trades. Existing restrictions remain in force.
