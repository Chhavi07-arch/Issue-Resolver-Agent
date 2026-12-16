from unittest.mock import AsyncMock

import httpx
import pytest

from issueops.config.settings import settings
from issueops.tools import github as gh, llm
from issueops.tools.errors import OperationError


@pytest.mark.parametrize('status,headers,category', [(401, {}, 'authentication'),
    (403, {}, 'permission'), (404, {}, 'not_found'), (429, {}, 'rate_limit'),
    (403, {'X-RateLimit-Remaining': '0'}, 'rate_limit'), (503, {}, 'upstream')])
async def test_failure_categories(monkeypatch, status, headers, category):
    monkeypatch.setattr(gh, '_make_client', lambda *a: httpx.AsyncClient(base_url='https://api.github.com',
        transport=httpx.MockTransport(lambda r: httpx.Response(status, headers=headers,
                                       json={'message': 'sensitive response must not be logged'}))))
    with pytest.raises(OperationError) as error:
        await gh.get_default_branch('owner', 'repo')
    assert error.value.category == category
    assert 'sensitive' not in str(error.value)


async def test_transient_reads_bounded_retry_and_retry_after(monkeypatch):
    count = 0
    def handler(request):
        nonlocal count
        count += 1
        return httpx.Response(429, headers={'Retry-After': '3'}, json={}) if count < 3 else httpx.Response(200, json={'ok': True})
    monkeypatch.setattr(gh, '_make_client', lambda *a: httpx.AsyncClient(
        base_url='https://api.github.com', transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(settings, 'max_inline_backoff', 10)
    sleep = AsyncMock()
    monkeypatch.setattr(gh.asyncio, 'sleep', sleep)
    assert await gh._get('/test') == {'ok': True}
    assert count == 3
    assert [c.args[0] for c in sleep.await_args_list] == [3, 3]


async def test_long_retry_after_returned_to_scheduler(monkeypatch):
    monkeypatch.setattr(gh, '_make_client', lambda *a: httpx.AsyncClient(base_url='https://api.github.com',
        transport=httpx.MockTransport(lambda r: httpx.Response(429, headers={'Retry-After': '600'}, json={}))))
    with pytest.raises(OperationError) as error:
        await gh._get('/test')
    assert error.value.retry_after == 600


async def test_non_idempotent_write_never_blindly_retried(monkeypatch):
    settings.live_writes_enabled = True
    count = 0
    def handler(request):
        nonlocal count
        count += 1
        raise httpx.ReadTimeout('lost', request=request)
    monkeypatch.setattr(gh, '_make_client', lambda *a: httpx.AsyncClient(base_url='https://api.github.com',
        transport=httpx.MockTransport(handler)))
    with pytest.raises(OperationError, match='network'):
        await gh._write('POST', '/repos/Chhavi07-arch/issueops-sandbox/pulls', {})
    assert count == 1


async def test_model_auth_not_retried_and_bad_json_is_model_error(monkeypatch):
    from openai import AuthenticationError
    error = AuthenticationError('sensitive', response=httpx.Response(401,
        request=httpx.Request('POST', 'https://model.invalid')), body={})
    call = AsyncMock(side_effect=error)
    monkeypatch.setattr(llm, '_call', call)
    with pytest.raises(OperationError) as exc:
        await llm.generate_text('test')
    assert exc.value.category == 'authentication'
    assert call.await_count == 1
    call = AsyncMock(return_value='not json')
    monkeypatch.setattr(llm, 'generate_text', call)
    from issueops.schemas.fix import FixResult
    with pytest.raises(OperationError, match='model'):
        await llm.generate_structured('test', FixResult)
    assert call.await_count == 2
