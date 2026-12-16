import asyncio
import hashlib
import hmac
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from issueops.app.main import app
from issueops.config.settings import settings
from issueops.runtime.store import Store

PAYLOAD = {'action': 'opened', 'issue': {'number': 42, 'title': 'Crash', 'body': None},
           'repository': {'owner': {'login': 'Chhavi07-arch'}, 'name': 'issueops-sandbox'}}


async def post(data=PAYLOAD, delivery='delivery-1', signed=True):
    raw = json.dumps(data).encode()
    headers = {'X-GitHub-Event': 'issues', 'X-GitHub-Delivery': delivery}
    if signed:
        headers['X-Hub-Signature-256'] = 'sha256=' + hmac.new(b'test-only-secret', raw, hashlib.sha256).hexdigest()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        return await client.post('/webhook/github', content=raw, headers=headers)


async def test_signed_input_durable_and_dry_run():
    response = await post()
    assert response.status_code == 202
    job = Store(settings.database_path).get(response.json()['run_id'])
    assert job['status'] == 'pending'
    assert job['state']['dry_run_writes'] is True


async def test_invalid_signature():
    assert (await post(signed=False)).status_code == 401


@pytest.mark.parametrize('data', [[], None, {}, {'action': 'opened'},
    {**PAYLOAD, 'issue': {'number': -1, 'title': 'x'}},
    {**PAYLOAD, 'issue': {'number': True, 'title': 'x'}},
    {**PAYLOAD, 'issue': {'number': 1, 'title': ' '}},
    {**PAYLOAD, 'repository': {'owner': None, 'name': 'x'}}])
async def test_malformed_shapes(data):
    assert (await post(data)).status_code == 422


async def test_allowlist_and_delivery_required():
    assert (await post(delivery='')).status_code == 422
    denied = {**PAYLOAD, 'repository': {'owner': {'login': 'someone'}, 'name': 'elsewhere'}}
    assert (await post(denied)).status_code == 403


async def test_concurrent_delivery_is_one_job_and_new_event_is_processable():
    responses = await asyncio.gather(*(post() for _ in range(20)))
    assert all(r.status_code == 202 for r in responses)
    assert sum(r.json()['status'] == 'accepted' for r in responses) == 1
    assert len({r.json()['run_id'] for r in responses}) == 1
    assert (await post(delivery='legitimate-reopened-event')).json()['status'] == 'accepted'


async def test_delivery_conflicting_body_is_rejected():
    await post()
    assert (await post({**PAYLOAD, 'action': 'reopened'})).status_code == 409


def test_lifespan_startup_health_and_readiness():
    with TestClient(app) as client:
        assert client.get('/health').json()['status'] == 'ok'
        assert client.get('/ready').status_code == 200


async def test_excessive_json_nesting_returns_client_error():
    raw = b'[' * 2000 + b']' * 2000
    signature = 'sha256=' + hmac.new(b'test-only-secret', raw, hashlib.sha256).hexdigest()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                                 base_url='http://test') as client:
        response = await client.post('/webhook/github', content=raw,
            headers={'X-GitHub-Event': 'issues', 'X-Hub-Signature-256': signature})
    assert response.status_code == 400


def test_non_ascii_signature_rejected_as_auth_error():
    from fastapi import HTTPException
    from issueops.app.main import _verify_signature
    with pytest.raises(HTTPException) as error:
        _verify_signature(b'{}', 'sha256=\u00e9')
    assert error.value.status_code == 401
