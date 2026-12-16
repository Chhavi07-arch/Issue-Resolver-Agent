"""GitHub REST adapter: typed failures, bounded reads, reconciled writes."""

import asyncio
import base64
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import httpx

from issueops.config.settings import settings
from issueops.tools.errors import OperationError

GitHubWriteError = OperationError
_STANDARD_ACCEPT = 'application/vnd.github+json'
_TEXT_MATCH_ACCEPT = 'application/vnd.github.text-match+json'


def _make_client(accept=_STANDARD_ACCEPT):
    headers = {'Accept': accept, 'X-GitHub-Api-Version': '2022-11-28'}
    if settings.github_token:
        headers['Authorization'] = f'Bearer {settings.github_token}'
    return httpx.AsyncClient(base_url=settings.github_api_base, headers=headers,
                             timeout=settings.http_timeout, follow_redirects=False)


def retry_delay(headers) -> float:
    value = headers.get('Retry-After', '')
    try:
        return max(0, float(value))
    except ValueError:
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError):
            try:
                return max(0, float(headers.get('X-RateLimit-Reset', '0')) - time.time())
            except ValueError:
                return 0


def response_error(response, stage) -> OperationError:
    status = response.status_code
    rate = status == 429 or (status == 403 and (
        response.headers.get('X-RateLimit-Remaining') == '0'
        or 'Retry-After' in response.headers or 'rate limit' in response.text.lower()))
    category = ('rate_limit' if rate else 'authentication' if status == 401 else
                'permission' if status == 403 else 'not_found' if status == 404 else
                'upstream' if status >= 500 else 'conflict')
    return OperationError(category, stage, retryable=rate or status >= 500,
                          retry_after=retry_delay(response.headers), status=status)


async def _request(method, path, *, params=None, body=None, accept=_STANDARD_ACCEPT,
                   allow_missing=False):
    # Only reads are retried here. An ambiguous write must return to reconciliation.
    attempts = settings.http_attempts if method == 'GET' else 1
    for attempt in range(attempts):
        try:
            async with _make_client(accept) as client:
                response = await client.request(method, path, params=params, json=body)
            if response.status_code == 404 and allow_missing:
                return None
            if not response.is_success:
                raise response_error(response, f'github_{method.lower()}')
            try:
                return response.json()
            except ValueError:
                raise OperationError('upstream', 'github_response', retryable=True) from None
        except httpx.RequestError:
            error = OperationError('network', f'github_{method.lower()}', retryable=True)
        except OperationError as exc:
            error = exc
        delay = max(error.retry_after, 2 ** attempt)
        if not error.retryable or attempt + 1 == attempts or delay > settings.max_inline_backoff:
            raise error from None
        await asyncio.sleep(delay)
    raise AssertionError('unreachable')


async def _get(path, params=None, accept=_STANDARD_ACCEPT, *, allow_missing=False):
    return await _request('GET', path, params=params, accept=accept, allow_missing=allow_missing)


def assert_write_allowed(owner, repo):
    if not settings.live_writes_enabled or f'{owner}/{repo}'.lower() not in settings.repo_allowlist:
        raise OperationError('permission', 'write_allowlist')
    if not settings.github_token:
        raise OperationError('authentication', 'github_configuration')


async def _write(method, path, json_body):
    parts = path.split('/')
    if len(parts) < 4 or parts[1] != 'repos':
        raise OperationError('permission', 'write_scope')
    assert_write_allowed(parts[2], parts[3])
    return await _request(method, path, body=json_body)


async def get_issue(owner, repo, issue_number):
    return await _get(f'/repos/{owner}/{repo}/issues/{issue_number}')


async def get_default_branch(owner, repo):
    data = await _get(f'/repos/{owner}/{repo}')
    if not data.get('default_branch'):
        raise OperationError('upstream', 'default_branch')
    return data['default_branch']


async def branch_sha(owner, repo, branch, *, allow_missing=False):
    data = await _get(f'/repos/{owner}/{repo}/git/ref/heads/{quote(branch, safe="/")}',
                      allow_missing=allow_missing)
    return data['object']['sha'] if data else None


async def file_data(owner, repo, path, ref):
    data = await _get(f'/repos/{owner}/{repo}/contents/{quote(path, safe="/")}', params={'ref': ref})
    if (not isinstance(data, dict) or data.get('type') != 'file'
            or data.get('encoding') != 'base64' or data.get('size', 0) > 200_000):
        raise OperationError('patch_validation', 'file_type_or_size')
    try:
        content = base64.b64decode(data['content']).decode('utf-8')
    except (ValueError, KeyError, UnicodeError):
        raise OperationError('patch_validation', 'file_encoding') from None
    return content, data['sha']


async def get_file_contents(owner, repo, path, ref=None):
    return (await file_data(owner, repo, path, ref or await get_default_branch(owner, repo)))[0]


async def list_repo_tree(owner, repo, max_paths=2000, ref=None):
    ref = ref or await get_default_branch(owner, repo)
    data = await _get(f'/repos/{owner}/{repo}/git/trees/{ref}', params={'recursive': '1'})
    if data.get('truncated'):
        raise OperationError('patch_validation', 'incomplete_tree')
    return [x['path'] for x in data['tree'][:max_paths]
            if x.get('type') == 'blob' and x.get('mode') == '100644']


async def search_code(owner, repo, query, max_results=5):
    data = await _get('/search/code', params={'q': f'{query} repo:{owner}/{repo}',
                                           'per_page': max_results}, accept=_TEXT_MATCH_ACCEPT)
    return [{'path': i['path'], 'html_url': i['html_url'],
             'snippet': (i.get('text_matches') or [{}])[0].get('fragment', '')}
            for i in data.get('items', [])[:max_results]]


async def search_issues(owner, repo, query, max_results=3):
    data = await _get('/search/issues', params={'q': f'{query} repo:{owner}/{repo} is:issue',
                                              'per_page': max_results})
    return [{k: i.get(k) for k in ('number', 'title', 'state', 'html_url')}
            for i in data.get('items', [])[:max_results]]


async def get_recent_commits(owner, repo, path=None, limit=3):
    data = await _get(f'/repos/{owner}/{repo}/commits', params={
        'per_page': min(limit, 10), **({'path': path} if path else {})})
    return [{'sha': i['sha'], 'message': i['commit']['message'].splitlines()[0],
             'date': i['commit']['author']['date'], 'html_url': i['html_url']}
            for i in data[:limit]]


async def create_branch(owner, repo, base_sha, new_branch):
    existing = await branch_sha(owner, repo, new_branch, allow_missing=True)
    if existing:
        # Contents and commit provenance are checked by the plan reconciler.
        return {'sha': existing, 'reconciled': True}
    return await _write('POST', f'/repos/{owner}/{repo}/git/refs',
                        {'ref': f'refs/heads/{new_branch}', 'sha': base_sha})


async def create_or_update_file(owner, repo, path, new_content, branch, commit_message,
                                *, original_content):
    content, sha = await file_data(owner, repo, path, branch)
    if content == new_content:
        return {'reconciled': True}
    if content != original_content:
        raise OperationError('conflict', 'stale_branch_file')
    return await _write('PUT', f'/repos/{owner}/{repo}/contents/{quote(path, safe="/")}', {
        'message': commit_message, 'content': base64.b64encode(new_content.encode()).decode(),
        'branch': branch, 'sha': sha})


async def _pages(path, params=None):
    result = []
    for page in range(1, 11):
        items = await _get(path, params={**(params or {}), 'per_page': 100, 'page': page})
        result.extend(items)
        if len(items) < 100:
            return result
    raise OperationError('conflict', 'reconciliation_page_limit')


async def create_draft_pr(owner, repo, title, body, head_branch, base_branch):
    prs = await _pages(f'/repos/{owner}/{repo}/pulls',
                      {'state': 'all', 'head': f'{owner}:{head_branch}', 'base': base_branch})
    if prs:
        pr = prs[0]
        if len(prs) != 1 or not pr.get('draft') or pr.get('state') != 'open' or pr.get('body') != body:
            raise OperationError('conflict', 'existing_pr')
        return pr
    return await _write('POST', f'/repos/{owner}/{repo}/pulls',
                        {'title': title, 'body': body, 'head': head_branch,
                         'base': base_branch, 'draft': True})


async def comment_on_issue(owner, repo, issue_number, body):
    # Caller supplies a stable, persisted body including the unique run marker.
    comments = await _pages(f'/repos/{owner}/{repo}/issues/{issue_number}/comments')
    matches = [c for c in comments if c.get('body') == body]
    if matches:
        return matches[0]
    return await _write('POST', f'/repos/{owner}/{repo}/issues/{issue_number}/comments', {'body': body})


async def check_branch_provenance(owner, repo, branch, base_sha, marker):
    head = await branch_sha(owner, repo, branch)
    if head == base_sha:
        return
    comparison = await _get(f'/repos/{owner}/{repo}/compare/{base_sha}...{head}')
    commits = comparison.get('commits', [])
    if (comparison.get('behind_by') or comparison.get('total_commits') != len(commits)
            or not commits or any(marker not in c['commit']['message'] for c in commits)):
        raise OperationError('conflict', 'branch_provenance')
