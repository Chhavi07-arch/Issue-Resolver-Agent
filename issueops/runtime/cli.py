"""Private operator commands; reports intentionally omit payloads and credentials."""

import argparse
import asyncio
import json

from issueops.config.settings import settings
from issueops.runtime.store import Store
from issueops.runtime.worker import process_one, worker_lock
from issueops.tools import github as gh
from issueops.tools.errors import OperationError


async def doctor():
    results = []
    for repository in sorted(settings.repo_allowlist):
        owner, repo = repository.split('/', 1)
        try:
            data = await gh._get(f'/repos/{owner}/{repo}')
            results.append({'repository': repository, 'read': 'passed',
                            'push_reported_by_api': data.get('permissions', {}).get('push'),
                            'default_branch': data.get('default_branch'),
                            'note': 'Read probe only; fine-grained write permission is not proven.'})
        except OperationError as exc:
            results.append({'repository': repository, 'error': exc.report()})
    return {'live_writes_enabled': settings.live_writes_enabled,
            'signing_configured': bool(settings.github_webhook_secret), 'repositories': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['doctor', 'drain', 'report', 'retry'])
    parser.add_argument('run_id', nargs='?')
    args = parser.parse_args()
    store = Store(settings.database_path)
    if args.command == 'doctor':
        result = asyncio.run(doctor())
    elif args.command == 'report':
        result = store.report(args.run_id)
    elif args.command == 'retry':
        store.retry(args.run_id, settings.max_run_attempts)
        result = {'run_id': args.run_id, 'status': 'pending'}
    else:
        async def drain():
            with worker_lock(store.path):
                store.recover(settings.max_run_attempts)
                while await process_one(store):
                    pass
            return {'status': 'no jobs currently due', 'note': 'Future retries require a running worker.'}
        result = asyncio.run(drain())
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
