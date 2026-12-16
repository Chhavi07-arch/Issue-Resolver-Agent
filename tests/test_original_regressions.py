"""These unchanged assertions also run against the original commit (see walkthrough)."""
import hashlib
import hmac
from unittest.mock import AsyncMock, patch

import httpx

from issueops.app import main as api
from issueops.config.settings import settings
from issueops.workflows import graph


async def test_missing_webhook_secret_fails_closed():
    settings.github_webhook_secret = ''
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app, raise_app_exceptions=False),
                                 base_url='http://test') as client:
        response = await client.post('/webhook/github', content=b'{}', headers={'X-GitHub-Event': 'ping'})
    assert response.status_code in (401, 403, 503)


async def test_malformed_signed_json_is_client_error():
    raw = b'{'
    signature = 'sha256=' + hmac.new(settings.github_webhook_secret.encode(), raw, hashlib.sha256).hexdigest()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api.app, raise_app_exceptions=False),
                                 base_url='http://test') as client:
        response = await client.post('/webhook/github', content=raw,
            headers={'X-GitHub-Event': 'issues', 'X-Hub-Signature-256': signature})
    assert response.status_code in (400, 422)


async def test_invalid_plan_does_not_analyze():
    with patch.object(graph, 'analyze_issue', AsyncMock(return_value={} )) as analyzer, \
         patch.object(graph, 'gather_repo_context', AsyncMock(return_value={})), \
         patch.object(graph, 'debug_root_cause', AsyncMock(return_value={'debug_result': {'escalate': True}})), \
         patch.object(graph, 'escalate_to_comment', AsyncMock(return_value={'current_step': 'escalated'})):
        result = await graph.build_graph().compile().ainvoke({'issue_id': 42, 'repo_owner': '',
            'repo_name': 'fixture', 'issue_title': 'test', 'errors': []})
    analyzer.assert_not_awaited()
    assert result['current_step'] == 'aborted'
