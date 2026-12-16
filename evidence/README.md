# Evidence index

- `before-audit.txt`: original 12-check audit rerun in the isolated Python environment; six failures, including the now-runnable planner regression. Local/mocked only.
- `regression-before.txt`: three unchanged regression assertions failing against original GitHub main.
- `regression-after.txt`: the same assertions on the reliability implementation.
- `tests-final.txt`, `test-results.xml`: actual final deterministic suite results. Model/GitHub integration fixtures are simulated and network is blocked.
- `simulated-demo.json`: locally injected permission failure and rejected-patch report, plus duplicate-job suppression.
- `fixture-results.txt`: approved deterministic local fixture behavior checks; no remote code execution.
- `live-demo.json`: generated only by an actual sandbox/model run; its own metadata states which part is local. An absent file means no live claim.
- `verification.txt`: lint, compile and app startup/shutdown results.

Live evidence: [issue #14](https://github.com/Chhavi07-arch/issueops-sandbox/issues/14),
[generated draft PR #15](https://github.com/Chhavi07-arch/issueops-sandbox/pull/15),
[bot comment](https://github.com/Chhavi07-arch/issueops-sandbox/issues/14#issuecomment-7773114332).
The live run used deterministic diagnosis and real GitHub APIs through a local signed webhook replay. The model endpoint failed DNS resolution; no live model-quality claim is made. Sandbox main SHA was identical before/after.

`live-pr-verification.json` and `live-pr.diff` are subsequent read-only GitHub checks.
`walkthrough.cast` is a genuine terminal recording of local tests and read-only GitHub PR inspection.
Replay with `uvx asciinema play evidence/walkthrough.cast`. It is not a recording of the original live writes.

None of the synthetic URLs in test fixtures are live evidence.

## Actual GitHub webhook delivery

The stronger demonstration is [issue #16](https://github.com/Chhavi07-arch/issueops-sandbox/issues/16)
→ [draft PR #17](https://github.com/Chhavi07-arch/issueops-sandbox/pull/17)
→ [comment](https://github.com/Chhavi07-arch/issueops-sandbox/issues/16#issuecomment-7773294590).
`live-webhook-demo.json` records the real GitHub delivery and GitHub-initiated redelivery, both HTTP 202.
The redelivery receipt says `duplicate`, and the journal still has one job/attempt; remote verification finds one PR and one run-marked comment.
`webhook-original-receipt.json`, `webhook-redelivery-receipt.json`, `webhook-pr-verification.json`, and `webhook-pr.diff` are independently retrieved API evidence. Header secrets are omitted. Delivery IDs are strings to preserve 64-bit integer precision.

`ci-verified.json` records the successful GitHub Actions run for implementation commit `3e3960a`, including the 62-test suite, Docker build and container smoke check. The local Docker daemon did not respond; the container was verified in CI.

`webhook-walkthrough.cast` is an additional real terminal recording inspecting the actual webhook evidence and PR #17. Both terminal recordings are read-only walkthroughs, not recordings of the write event itself. The temporary ngrok/server processes were stopped after capture.
