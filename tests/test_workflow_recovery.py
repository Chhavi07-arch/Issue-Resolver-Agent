from unittest.mock import AsyncMock

import httpx
import pytest

from issueops.config.settings import settings
from issueops.runtime.store import Store
from issueops.runtime.worker import process_one, worker_lock
from issueops.schemas.analysis import IssueAnalysis
from issueops.schemas.debug import DebugResult
from issueops.schemas.fix import FileEdit, FixResult
from issueops.tools import github as gh, llm
from tests.fake_github import FakeGitHub


@pytest.fixture
def pipeline(monkeypatch, state):
    fake = FakeGitHub()
    monkeypatch.setattr(gh, '_make_client', lambda *a: httpx.AsyncClient(
        transport=httpx.MockTransport(fake.handle), base_url='https://api.github.com'))
    monkeypatch.setattr(settings, 'live_writes_enabled', True)
    monkeypatch.setattr(settings, 'openai_api_key', 'fixture-model')

    async def model(prompt, schema):
        if schema is IssueAnalysis:
            return schema(issue_type='bug', severity='high', keywords=['IndexError'], suspected_files=['app.py'],
                          summary='Last item index exceeds valid range', duplicate_likelihood=0)
        if schema is DebugResult:
            return schema(root_cause='len(items) is one past the last valid index.', confidence=.9,
                          diagnosis_confidence=.9, escalate=False, relevant_files=['app.py'],
                          suggested_fix_approach='Use items[-1] for the last element.', reasoning='Direct source evidence.')
        if schema is FixResult:
            return schema(patch_plan='Use negative indexing for the last item.', files_to_modify=['app.py'],
                proposed_edits=[FileEdit(path='app.py', change_summary='Correct index',
                    find_snippet='items[len(items)]', replace_with='items[-1]')], confidence=.9)
        raise AssertionError(schema)
    monkeypatch.setattr(llm, 'generate_structured', model)
    state['dry_run_writes'] = False
    state['disable_llm'] = False
    store = Store(settings.database_path)
    store.checkpoint(state['run_id'], state)
    return fake, store, state


async def test_complete_actual_graph_fix_path(pipeline):
    fake, store, state = pipeline
    assert await process_one(store)
    job = store.get(state['run_id'])
    assert job['status'] == 'succeeded', job['error']
    assert job['state']['analysis']['source'] == 'llm'
    assert job['state']['debug_result']['source'] == 'llm'
    assert len(fake.prs) == 1 and fake.prs[0]['draft']
    assert len(fake.commits) == len(fake.comments) == 1
    assert 'items[-1]' in next(v for k, v in fake.files.items() if k != 'main')['app.py']
    assert not await process_one(store)
    assert store.enqueue('test-delivery', 'digest', state) == (state['run_id'], False)


async def test_complete_graph_dry_run(pipeline):
    fake, store, state = pipeline
    state['dry_run_writes'] = True
    store.checkpoint(state['run_id'], state)
    await process_one(store)
    result = store.get(state['run_id'])
    assert result['status'] == 'succeeded', result['error']
    assert result['state']['current_step'] == 'dry_run'
    assert not fake.writes and result['state']['pr_url'] is None


async def test_actual_graph_escalation(pipeline, monkeypatch):
    fake, store, state = pipeline
    original = llm.generate_structured
    async def low_confidence(prompt, schema):
        if schema is DebugResult:
            return schema(root_cause='Insufficient evidence to choose a safe fix.', confidence=.2, escalate=True,
                suggested_fix_approach='Human investigation', reasoning='Ambiguous', relevant_files=['app.py'])
        return await original(prompt, schema)
    monkeypatch.setattr(llm, 'generate_structured', low_confidence)
    await process_one(store)
    job = store.get(state['run_id'])
    assert job['status'] == 'succeeded', job['error']
    assert job['state']['current_step'] == 'escalated'
    assert len(fake.comments) == 1 and not fake.prs and not fake.commits


@pytest.mark.parametrize('operation', ['branch', 'commit', 'pr', 'comment'])
async def test_lost_write_response_reconciles_after_restart(pipeline, operation):
    fake, store, state = pipeline
    fake.lost_response = operation
    await process_one(store)
    job = store.get(state['run_id'])
    assert job['status'] == 'pending', job['error']
    assert job['error']['category'] == 'network'
    assert job['state']['write_plan']
    # Simulate process restart while preserving remote effects and the SQLite volume.
    reopened = Store(store.path)
    reopened.recover(3)
    with reopened.connect() as db:
        db.execute('UPDATE jobs SET next_at=0')
    await process_one(reopened)
    recovered = reopened.get(state['run_id'])
    assert recovered['status'] == 'succeeded', recovered['error']
    assert recovered['attempts'] == 2
    assert len(fake.heads) == 2
    assert len(fake.commits) == len(fake.prs) == len(fake.comments) == 1
    assert len(fake.writes) == 4


async def test_permission_failure_is_not_diagnosis_success(pipeline):
    fake, store, state = pipeline
    fake.deny = True
    await process_one(store)
    report = store.report(state['run_id'])
    assert report['status'] == 'failed' and report['error']['category'] == 'permission'
    assert report['attempts'] == 1 and report['pr_url'] is None
    assert not fake.writes
    assert not await process_one(store)


async def test_explicit_retry_permission_after_repair(pipeline):
    fake, store, state = pipeline
    fake.deny = True
    await process_one(store)
    fake.deny = False
    store.retry(state['run_id'], 3)
    await process_one(store)
    assert store.get(state['run_id'])['status'] == 'succeeded'


async def test_process_death_recovery_is_bounded(state):
    store = Store(settings.database_path)
    for _ in range(3):
        assert store.claim(3)['status'] == 'running'
        store = Store(store.path)
        store.recover(3)
    assert store.get(state['run_id'])['status'] == 'failed'
    assert not store.claim(3)
    from issueops.tools.errors import OperationError
    with pytest.raises(OperationError):
        store.retry(state['run_id'], 3)


async def test_parallel_claim_cannot_duplicate_job(state):
    import asyncio
    store = Store(settings.database_path)
    claims = await asyncio.gather(*(asyncio.to_thread(store.claim, 3) for _ in range(10)))
    assert sum(c is not None for c in claims) == 1


def test_second_worker_lock_is_rejected(tmp_path):
    with worker_lock(str(tmp_path / 'store')):
        with pytest.raises(RuntimeError):
            with worker_lock(str(tmp_path / 'store')):
                pass


async def test_changed_base_blocks_recovery_writes(pipeline):
    fake, store, state = pipeline
    fake.lost_response = 'branch'
    await process_one(store)
    fake.heads['main'] = 'someone-elses-commit'
    with store.connect() as db:
        db.execute('UPDATE jobs SET next_at=0')
    await process_one(store)
    report = store.report(state['run_id'])
    assert report['error']['category'] == 'conflict'
    assert not fake.commits and not fake.prs


async def test_model_failure_does_not_silently_fallback(pipeline, monkeypatch):
    from issueops.tools.errors import OperationError
    fake, store, state = pipeline
    monkeypatch.setattr(llm, 'generate_structured', AsyncMock(side_effect=OperationError('model', 'structured_output')))
    await process_one(store)
    assert store.report(state['run_id'])['error']['category'] == 'model'
    assert not fake.writes


async def test_actual_graph_no_llm_fix_path(pipeline):
    fake, store, state = pipeline
    state['disable_llm'] = True
    state['issue_body'] = 'app.py raises IndexError retrieving the last item.'
    store.checkpoint(state['run_id'], state)
    await process_one(store)
    job = store.get(state['run_id'])
    assert job['status'] == 'succeeded', job['error']
    assert job['state']['debug_result']['source'] == 'deterministic'
    assert len(fake.prs) == 1 and fake.prs[0]['draft']
