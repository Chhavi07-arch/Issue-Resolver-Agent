# Reproducible reliability walkthrough

Use Python 3.11 and `requirements.lock`. Run from the repository root. Never use the original live `.env` for tests.

## 1. Deterministic local checks

```sh
ISSUEOPS_ENV_FILE=/dev/null python -m pytest -q
ISSUEOPS_ENV_FILE=/dev/null python -m pytest -vv tests/test_original_regressions.py
ISSUEOPS_ENV_FILE=/dev/null python -m pytest -vv tests/test_workflow_recovery.py
ISSUEOPS_ENV_FILE=/dev/null python -m scripts.demo_simulated
python -m scripts.fixture_check
python -m scripts.smoke
```

The complete graph tests use real LangGraph nodes and simulated GitHub/model responses, not live APIs. `demo_simulated` records duplicate suppression, an injected permission failure and an invalid patch with zero GitHub mutations. Four recovery tests inject a lost response after GitHub has accepted a branch, commit, PR, or comment; each recovers without repeating the effect.

The unchanged `tests/test_original_regressions.py` assertions fail against original commit `26eb4f2ff2c440245c893391275078ea8199087c` and pass on the reliability branch. To reproduce, check out that commit in a separate worktree, copy just this test file into an isolated temporary test directory, point `PYTHONPATH` at the old worktree, clear all API credentials and run pytest with `--asyncio-mode=auto`. Do not use this branch's `tests/conftest.py` against the old code: it imports the new job store. Recorded commands and results are in `evidence/`.

## 2. Optional sandbox live demonstration

This creates real sandbox objects. Only `Chhavi07-arch/issueops-sandbox` is allowed. Use the CLI's existing credential privately or a scoped GitHub token; provide model credentials through the environment. Do not paste keys into commands, logs, screenshots, or this repository.

Required isolated environment values:

```text
ISSUEOPS_ENV_FILE=/dev/null
ALLOWED_REPOSITORIES=Chhavi07-arch/issueops-sandbox
LIVE_WRITES_ENABLED=true
DATABASE_PATH=/private/persistent/location/demo.sqlite3
DISABLE_LLM=false
LLM_PROVIDER=openai
OPENAI_BASE_URL=<your configured endpoint>
OPENAI_MODEL=<your available model>
GITHUB_TOKEN=<secret supplied privately>
OPENAI_API_KEY=<secret supplied privately>
```

```sh
python -m issueops.runtime.cli doctor
python -m scripts.demo_live --live
# If model access is blocked, explicitly select and label deterministic diagnosis:
python -m scripts.demo_live --live --no-llm
```

The script creates a dedicated `demo/reliability-fixture-*` base branch, fixes its `app.py` to the controlled off-by-one fixture, opens a clearly labeled real issue, replays its signed event through the **local ASGI webhook endpoint**, runs the durable worker with real GitHub APIs (and the model unless explicitly disabled), and resends the delivery ID. It records the real issue, diagnosis, diff, draft PR/comment URLs and duplicate receipt in `evidence/live-demo.json`. It does not change sandbox main or merge/close anything. The fixture's expected empty-list behavior remains `IndexError`.

A local signed replay proves local ingestion and real integration operations. It does **not** prove GitHub delivered to a public hosted receiver. To verify that separately, deploy this branch to an existing authorized service with a private persistent volume and one worker, configure the sandbox webhook URL/secret and verify a GitHub delivery receipt. Do not route other repositories to it or run arbitrary target code.

If the script reports a pending retry, keep the service configured for the same durable database and demo base branch. Inspect its private run report. Repair credentials/permissions before `retry`; respect the maximum attempts. Preserve partial branches/PRs for reconciliation.

The configured Azure model hostname failed DNS resolution during this session. The deterministic live demo uses an AST rule for a simple last-item index bug and makes no model-quality claim. The browser automation tool was unavailable; the walkthrough uses real terminal recordings instead.

## Recorded walkthrough

```sh
uvx asciinema play evidence/walkthrough.cast
# Re-record only local tests and read-only GitHub inspection:
uvx asciinema rec -c 'python -m scripts.record_walkthrough' evidence/new-walkthrough.cast
```

The recording shows actual execution output. The writes themselves are evidenced by the confirmed issue, draft PR, diff, comment and private run journal. It does not replay the original creation event.

## Reproduce actual GitHub-originated delivery

The existing sandbox webhook (ID `624079328`) points at `https://barbecue-escapade-wildness.ngrok-free.dev/webhook/github`. The successful run restored this existing tunnel temporarily; its configuration/secret was not changed.

Use isolated environment variables from section 2, explicitly set `DISABLE_LLM=true` for the deterministic fixture, set `TARGET_BASE_BRANCH` to the fixture branch and configure the matching webhook secret privately. Use a fresh persistent `DATABASE_PATH`. Then run these in separate terminals:

```sh
uvicorn issueops.app.main:app --host 127.0.0.1 --port 8765 --workers 1
ngrok http http://127.0.0.1:8765 --url https://barbecue-escapade-wildness.ngrok-free.dev
```

Open a clearly labeled sandbox issue describing the fixture's last-element `IndexError`, as in issue #16. GitHub sends the signed event itself. Inspect the sandbox webhook delivery receipt and private run report; both should point to one run and the resulting draft PR. Use GitHub's Redeliver action on that delivery to demonstrate the `duplicate` receipt. The same delivery must keep one run/attempt and one draft PR/comment. Stop the temporary tunnel/server afterward. Do not claim permanent availability from this demo.

```sh
uvx asciinema play evidence/webhook-walkthrough.cast
```
