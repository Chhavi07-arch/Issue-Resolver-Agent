"""Local injected failures. Every GitHub response is simulated; no sockets used."""
import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx

from issueops.config.settings import settings
from issueops.runtime.store import Store
from issueops.runtime.worker import process_one
from issueops.runtime.writes import prepare_plan
from issueops.schemas.fix import FileEdit, FixResult
from issueops.tools import github as gh
from issueops.tools.errors import OperationError
from tests.fake_github import FakeGitHub, ORIGINAL


async def run():
    result = {'evidence_type': 'LOCAL, SIMULATED GitHub failures; no real network or model calls'}
    with tempfile.TemporaryDirectory() as directory:
        fake = FakeGitHub(deny=True)
        state = dict(issue_id=42, repo_owner='Chhavi07-arch', repo_name='issueops-sandbox',
            issue_title='app.py crash', issue_body='app.py raises IndexError.',
            analysis=None, debug_result=None, fix_result=None, pr_url=None, issue_comment_url=None,
            errors=[], current_step='received', disable_llm=True, dry_run_writes=True,
            repo_context={'base_branch': 'main', 'base_sha': 'base', 'file_snippets': {'app.py': ORIGINAL}})
        store = Store(directory + '/jobs.sqlite3')
        run_id, created = store.enqueue('simulated-delivery', 'fixture-digest', state)
        duplicate, again = store.enqueue('simulated-delivery', 'fixture-digest', state)
        result['duplicate_delivery'] = {'first_created': created, 'second_created': again,
                                        'same_run_id': duplicate == run_id}
        with patch.object(gh, '_make_client', lambda *a: httpx.AsyncClient(base_url='https://api.github.com',
                              transport=httpx.MockTransport(fake.handle))):
            await process_one(store)
        result['permission_failure'] = store.report(run_id)
        state = store.get(run_id)['state']
        invalid = FixResult(patch_plan='Injected invalid syntax', files_to_modify=['app.py'], confidence=.9,
            proposed_edits=[FileEdit(path='app.py', change_summary='invalid fixture',
                                    find_snippet='return items[len(items)]', replace_with='return (')])
        try:
            await prepare_plan(state, invalid, {'pr_title': 'fixture', 'pr_body': 'fixture', 'commit_message': 'fixture'})
        except OperationError as error:
            result['rejected_patch'] = {**error.report(), 'github_mutations': len(fake.writes)}
    print(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    settings.openai_api_key = settings.gemini_api_key = settings.omium_api_key = ''
    settings.live_writes_enabled = False
    evidence = asyncio.run(run())
    Path('evidence/simulated-demo.json').write_text(json.dumps(evidence, indent=2) + '\n')
