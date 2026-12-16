"""Deterministic CI: no credential discovery, sockets, or external writes."""
import os
import socket

for key in ('GITHUB_TOKEN', 'GITHUB_WEBHOOK_SECRET', 'OPENAI_API_KEY', 'GEMINI_API_KEY', 'OMIUM_API_KEY', 'TAVILY_API_KEY'):
    os.environ[key] = ''
os.environ['ISSUEOPS_ENV_FILE'] = '/dev/null'
os.environ['LIVE_WRITES_ENABLED'] = 'false'

import pytest
from issueops.config.settings import settings
from issueops.runtime.store import Store


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    def blocked(*args, **kwargs):
        raise AssertionError('Real network forbidden in tests')
    monkeypatch.setattr(socket.socket, 'connect', blocked)
    monkeypatch.setattr(settings, 'github_webhook_secret', 'test-only-secret')
    monkeypatch.setattr(settings, 'github_token', 'fixture-not-a-credential')
    monkeypatch.setattr(settings, 'live_writes_enabled', False)
    monkeypatch.setattr(settings, 'allowed_repositories', 'Chhavi07-arch/issueops-sandbox')
    monkeypatch.setattr(settings, 'database_path', str(tmp_path / 'jobs.db'))
    monkeypatch.setattr(settings, 'disable_llm', True)
    monkeypatch.setattr(settings, 'openai_api_key', '')
    monkeypatch.setattr(settings, 'gemini_api_key', '')
    monkeypatch.setattr(settings, 'max_inline_backoff', 0)


@pytest.fixture
def state():
    initial = dict(issue_id=42, repo_owner='Chhavi07-arch', repo_name='issueops-sandbox',
        issue_title='Bug in app.py', issue_body='app.py crashes with IndexError retrieving last item.',
        analysis=None, repo_context={'base_branch': 'main', 'base_sha': 'base',
            'file_snippets': {'app.py': 'a = 1\nb = 1\n'}}, debug_result=None, fix_result=None,
        pr_url=None, issue_comment_url=None, errors=[], current_step='received',
        disable_llm=True, dry_run_writes=True)
    store = Store(settings.database_path)
    run_id, _ = store.enqueue('test-delivery', 'digest', initial)
    return store.get(run_id)['state']
