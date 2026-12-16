# IssueOps

GitHub issue investigation and draft patch proposals, built by [Chhavi](https://github.com/Chhavi07-arch). FastAPI receives signed issue events; five LangGraph agents validate input, analyze the issue, gather repository evidence, diagnose it, and propose a patch or investigation comment. Every resulting PR stays a draft for human review.

This is a single-worker reliability prototype. Syntax checks and routing confidence are not proof that a patch fixes a bug. Hosted availability is not established.

## What is enforced

- Missing signing configuration fails closed (503); invalid signatures return 401; malformed JSON/required fields return 400/422. Only configured repositories and `opened`/`reopened` issue events are accepted.
- SQLite stores delivery IDs, input fingerprints, run state, attempts, stage events, and validated write plans. Concurrent duplicate delivery IDs create one job; a reused ID with changed content returns 409. A different delivery ID remains processable.
- Invalid planner input ends the actual LangGraph workflow before analysis or external calls.
- Edits use full files at one immutable base commit. Unique, non-overlapping replacements to the same file are combined; stale, ambiguous, overlapping, out-of-scope, hidden-path, and empty changes are rejected.
- Every final file must pass verification before any GitHub mutation. Python uses `ast.parse` without dedenting; JSON uses parsing. Other languages are inconclusive and blocked. No repository build scripts or arbitrary repository code run on the host.
- A persisted plan and stable run marker reconcile branches, file commits, draft PRs, and comments after interrupted or ambiguous writes. Existing unexpected changes cause conflicts. No exactly-once guarantee spans SQLite and GitHub.
- Authentication, permission, hidden/absent resources, rate limits, network, upstream, model, patch-validation, verification, and conflict failures remain distinct. Authorization failures are not automatically retried. Eligible reads retry at most three times; writes return to reconciliation. Retry-After is honored, including durable scheduling for long waits.
- Dry-run returns an explicit preview, null PR/comment URLs, and zero GitHub writes. Live mode requires both `LIVE_WRITES_ENABLED=true` and the repository allowlist at the adapter boundary.

## Setup and checks

Use Python 3.11 in a directory outside synced Desktop folders:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
cp .env.example .env
# Fill credentials privately. Keep LIVE_WRITES_ENABLED=false initially.
python -m pytest -q
ruff check issueops tests scripts
python -m compileall -q issueops
python -m scripts.smoke
uvicorn issueops.app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

`requirements.lock` pins the tested environment, including test tools. CI performs lint, deterministic regression/workflow tests, compilation, and application startup/shutdown. Tests clear credentials, use temporary databases, and block real sockets.

For a deployment, bind to `0.0.0.0` behind HTTPS, keep a private persistent volume for `DATABASE_PATH`, and run **one process/replica**. A file lock rejects a second worker on the same database. Protect the database directory: it contains issue text, repository snapshots and proposed patches. No new hosting or paid infrastructure is required by this change.

## Operation and recovery

`GET /health` is liveness. `GET /ready` reports configuration and worker readiness without secrets; it does not prove external authorization. The webhook is `POST /webhook/github` and requires `X-GitHub-Delivery`, `X-GitHub-Event`, and `X-Hub-Signature-256`.

```sh
python -m issueops.runtime.cli doctor
python -m issueops.runtime.cli report RUN_ID
python -m issueops.runtime.cli retry RUN_ID
python -m issueops.runtime.cli drain
```

The private `doctor` command probes allowlisted repository reads and reports the API's push-permission flag; only a real write proves that write path. Reports include correlation ID, stage, outcome, error category, validation and recovery guidance, but omit issue bodies and file contents. Remote Omium payload tracing is disabled; operational events remain in SQLite.

Runs transition `pending → running → succeeded/failed`; eligible failures return to `pending` with backoff. On restart, interrupted jobs recover while attempts remain (default three total claims). After repairing an authorization/configuration problem, explicitly retry a failed run within that budget. Successful deliveries are never reset. `drain` processes jobs currently due; leave the server running for scheduled retries. Do not erase the journal to bypass the attempt bound.

If base or branch content changes during recovery, inspect the conflict. A partial branch or PR can remain for review; the service does not delete remote work. Each file uses a compare-and-swap blob SHA. Multi-file commits are sequential, not atomic.

## Evidence and limitations

[Sandbox issue #16](https://github.com/Chhavi07-arch/issueops-sandbox/issues/16) produced
[draft PR #17](https://github.com/Chhavi07-arch/issueops-sandbox/pull/17) through a real GitHub-originated signed webhook and a temporary session on the existing ngrok endpoint. GitHub redelivery returned the same run ID with no additional job, PR or comment. Sandbox main was unchanged. The run used deterministic AST diagnosis; the configured Azure model endpoint did not resolve in DNS. This is live integration evidence, not live model-quality or permanent-hosting evidence. An earlier [local-replay demo](evidence/live-demo.json) produced PR #15.

The temporary public receiver/tunnel was stopped after evidence capture. CI verifies the Python suite and container build/startup; see [recorded CI results](evidence/ci-verified.json).

See [the reproducible walkthrough](docs/WALKTHROUGH.md), [product scope](PRODUCT.md), and [evidence index](evidence/README.md). Evidence distinguishes local tests, simulated integrations, model-assisted live GitHub operations, and hosted webhook delivery.

The workflow never auto-merges, closes issues, or deploys target applications. It handles at most two changed files, uses heuristic retrieval, and does not establish semantic correctness. The earlier forced patch modes and diagnosis-only PR bypass were removed: rejected generation stays rejected or escalates without a code PR. Explicit no-model mode uses heuristics, a narrow AST rule for a last-item index bug, and can escalate; provider failures never silently become successful heuristic diagnoses.

SQLite plus a process lock is a single-host design, not a distributed queue. Delivery records currently have no automatic retention policy; removing them loses replay protection. GitHub reconciliation lists at most 1,000 PRs/comments and fails closed beyond that limit. External edits and changed or deleted comments can require manual reconciliation. No throughput, success-rate, production-readiness, or always-on deployment claim is made.

A [Dockerfile](Dockerfile) is included for an existing container host. Mount a private volume at `/data`, supply secrets through the host, expose port 8000 behind HTTPS, and use one replica. Container build/runtime verification is reported separately from the Python startup smoke check.
