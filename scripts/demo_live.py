"""Sandbox-only live demo: real GitHub/model APIs, locally signed webhook replay.

Run with --live only after reviewing docs/WALKTHROUGH.md. Never reads the original .env.
"""
import argparse
import asyncio
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

import httpx

from issueops.app.main import app
from issueops.config.settings import settings
from issueops.runtime.store import Store
from issueops.runtime.worker import process_one, worker_lock
from issueops.tools import github as gh

SANDBOX = 'Chhavi07-arch/issueops-sandbox'
FIXTURE = 'def get_last(items):\n    """Return the last element; empty input raises IndexError."""\n    return items[len(items)]\n'


async def main(args):
    if not args.live:
        raise SystemExit('Explicit --live required. Read docs/WALKTHROUGH.md first.')
    if settings.repo_allowlist != {SANDBOX.lower()} or not settings.live_writes_enabled:
        raise SystemExit('Demo requires ONLY the sandbox allowlist and LIVE_WRITES_ENABLED=true.')
    if not args.no_llm and (not settings.llm_available or settings.disable_llm):
        raise SystemExit('Configure a model or explicitly choose --no-llm for the deterministic demo.')
    if args.no_llm:
        settings.disable_llm = True
    owner, repo = SANDBOX.split('/')
    store = Store(settings.database_path)
    tag = time.strftime('%Y%m%d-%H%M%S', time.gmtime())
    base_branch = f'demo/reliability-fixture-{tag}'
    # Preserve main: prepare a dedicated base branch with the controlled bug.
    base_sha = await gh.branch_sha(owner, repo, await gh.get_default_branch(owner, repo))
    await gh.create_branch(owner, repo, base_sha, base_branch)
    old, _ = await gh.file_data(owner, repo, 'app.py', base_branch)
    await gh.create_or_update_file(owner, repo, 'app.py', FIXTURE, base_branch,
                                  'demo: isolated last-item regression fixture', original_content=old)
    settings.target_base_branch = base_branch
    issue = await gh._write('POST', f'/repos/{SANDBOX}/issues', {
        'title': f'[IssueOps reliability demo {tag}] get_last raises IndexError for non-empty input',
        'body': f'''Controlled demo on base branch `{base_branch}` (main is unchanged).

In app.py, `get_last([10, 20, 30])` should return `30` but raises IndexError.
The function uses `items[len(items)]`. Diagnose the off-by-one error and propose a minimal fix.
Keep the existing behavior for empty input: IndexError is expected.

This issue will be processed by the local IssueOps receiver with live GitHub access; diagnosis mode is recorded in the run report.
The signed webhook is replayed locally; this is not evidence of hosted webhook delivery.
Human review is required. Do not merge or close this issue automatically.'''
    })
    payload = {'action': 'opened', 'issue': {'number': issue['number'], 'title': issue['title'], 'body': issue['body']},
               'repository': {'name': repo, 'owner': {'login': owner}}}
    raw = json.dumps(payload).encode()
    if not settings.github_webhook_secret:
        settings.github_webhook_secret = secrets.token_hex(32)
    delivery = 'live-demo-' + tag
    headers = {'X-GitHub-Event': 'issues', 'X-GitHub-Delivery': delivery,
               'X-Hub-Signature-256': 'sha256=' + hmac.new(settings.github_webhook_secret.encode(), raw, hashlib.sha256).hexdigest()}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://local-demo') as client:
        response = await client.post('/webhook/github', content=raw, headers=headers)
        response.raise_for_status()
        run_id = response.json()['run_id']
        with worker_lock(store.path):
            store.recover(settings.max_run_attempts)
            while True:
                await process_one(store)
                job = store.get(run_id)
                if job['status'] in ('succeeded', 'failed'):
                    break
                delay = max(0, job['next_at'] - time.time())
                if delay > 60:
                    break  # report queued recovery instead of ignoring Retry-After
                await asyncio.sleep(max(.1, delay))
        replay = await client.post('/webhook/github', content=raw, headers=headers)
    job = store.get(run_id)
    main_after = await gh.branch_sha(owner, repo, await gh.get_default_branch(owner, repo))
    evidence = {'evidence_type': ('LIVE GitHub, DETERMINISTIC diagnosis (no LLM); LOCAL signed ASGI webhook replay' if args.no_llm else 'LIVE GitHub and model; LOCAL signed ASGI webhook replay'),
                'issue_url': issue['html_url'], 'demo_base_branch': base_branch,
                'demo_base_url': f'https://github.com/{SANDBOX}/tree/{base_branch}',
                'run_report': store.report(run_id), 'duplicate_response': replay.json(),
                'diagnosis': job['state'].get('debug_result'),
                'diffs': (job['state'].get('write_plan') or {}).get('diffs'),
                'main_modified': main_after != base_sha, 'main_before_sha': base_sha, 'main_after_sha': main_after, 'hosted_webhook_verified': False}
    Path(args.output).write_text(json.dumps(evidence, indent=2) + '\n')
    print(json.dumps(evidence, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true')
    parser.add_argument('--no-llm', action='store_true', help='Explicit deterministic fixture diagnosis; not model evidence')
    parser.add_argument('--output', default='evidence/live-demo.json')
    args = parser.parse_args()
    if os.environ.get('ISSUEOPS_ENV_FILE') != '/dev/null':
        raise SystemExit('Set ISSUEOPS_ENV_FILE=/dev/null and supply only isolated environment variables.')
    asyncio.run(main(args))
