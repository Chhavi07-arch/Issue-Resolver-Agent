# IssueOps product scope

IssueOps prepares an investigation and draft patch from a signed GitHub issue event. It is a constrained prototype for demonstrating integration diagnosis, safe automation, recovery, and human review. It does not promise autonomous resolution.

The architecture remains FastAPI → SQLite queue → five LangGraph agents → GitHub REST. The planner rejects invalid input; the analyzer classifies the issue; repository context captures full evidence at an immutable base SHA; the debug agent produces structured diagnosis; the fix agent validates a proposed patch or prepares an escalation comment. Low confidence and an explicit model escalation are respected. Confidence is a routing heuristic, not a measured correctness probability.

A durable write plan is saved before any mutation. Run-specific branch names and markers allow recovery to discover already-completed operations. Files are compared to expected original/final content and updated with GitHub blob SHAs. A PR is opened only after all final files pass syntax validation; a lost PR/comment response is reconciled before another write. This reduces duplicate effects without claiming a transaction across SQLite and GitHub.

Failures retain operational meaning. Credential and permission failures stop automatic retries. Rate limits and temporary network/upstream errors use bounded backoff and provider retry windows. Invalid model output has a bounded structured-output retry. A rejected patch has one feedback attempt; failure then stops. Missing repository evidence cannot become a successful diagnosis.

Deployment requires one process, a persistent private database volume, HTTPS, signing configuration, an explicit repository allowlist and scoped credentials. The existing public tunnel was unavailable initially, then successfully restored temporarily for a real GitHub-originated issue event and redelivery. Issue #16 produced draft PR #17. The receiver/tunnel was stopped after capture; no permanent deployment claim is made. The latest inspected Railway deployment status was inactive. No new infrastructure or billing change is part of this iteration.

Validation covers syntax for Python/JSON, not behavioral correctness. Other languages fail as inconclusive. Tests use deterministic model fixtures and simulated GitHub HTTP; the live demo is identified separately. No arbitrary repository test/build command is executed. Approved local fixture checks reproduce the demonstration bug and verify the expected simple repair.

See [README](README.md), [walkthrough](docs/WALKTHROUGH.md), and [evidence](evidence/README.md) for commands and actual recorded outcomes. Unverified historic speed, success, deployment and tracing claims have been removed.
