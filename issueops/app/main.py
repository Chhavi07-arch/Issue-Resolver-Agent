"""Authenticated webhook ingestion into a durable single-worker queue."""

import asyncio
import hashlib
import hmac
import json
import logging
import re
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from issueops.config.settings import settings
from issueops.runtime.store import Store
from issueops.runtime.worker import serve, worker_lock
from issueops.tools.errors import OperationError

logging.basicConfig(level=settings.log_level, format='%(asctime)s %(levelname)s %(name)s %(message)s')
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app):
    store = Store(settings.database_path)
    with worker_lock(store.path):
        store.recover(settings.max_run_attempts)
        task = asyncio.create_task(serve(store))
        app.state.worker = task
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title='IssueOps', version='0.2.0', lifespan=lifespan)


class Owner(BaseModel):
    model_config = ConfigDict(strict=True)
    login: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9-]{0,38}$')


class Repository(BaseModel):
    model_config = ConfigDict(strict=True)
    name: str = Field(pattern=r'^[A-Za-z0-9_.-]{1,100}$')
    owner: Owner


class Issue(BaseModel):
    model_config = ConfigDict(strict=True)
    number: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=1000)
    body: str | None = Field(default=None, max_length=100_000)


class IssueEvent(BaseModel):
    model_config = ConfigDict(strict=True)
    action: str
    issue: Issue
    repository: Repository


@app.get('/health')
async def health():
    return {'status': 'ok', 'version': '0.2.0'}


@app.get('/ready')
async def ready():
    worker = getattr(app.state, 'worker', None)
    checks = {'signing_configured': bool(settings.github_webhook_secret),
              'allowlist_configured': bool(settings.repo_allowlist),
              'worker_running': bool(worker and not worker.done()),
              'github_credential_configured': bool(settings.github_token),
              'model_configured_or_disabled': settings.llm_available or settings.disable_llm}
    if not all(checks.values()):
        from fastapi.responses import JSONResponse
        return JSONResponse({'ready': False, 'checks': checks}, status_code=503)
    return {'ready': True, 'checks': checks, 'note': 'Configuration only; use the private doctor CLI to test access.'}


def _verify_signature(payload, signature_header):
    if not settings.github_webhook_secret.strip():
        raise HTTPException(503, 'Webhook signing is not configured')
    expected = 'sha256=' + hmac.new(settings.github_webhook_secret.encode(), payload, hashlib.sha256).hexdigest()
    if (not signature_header or not re.fullmatch(r"sha256=[0-9a-f]{64}", signature_header)
            or not hmac.compare_digest(expected, signature_header)):
        raise HTTPException(401, 'Invalid or missing signature')


@app.post('/webhook/github', status_code=202)
async def github_webhook(request: Request, x_github_event: str | None = Header(default=None),
                         x_hub_signature_256: str | None = Header(default=None),
                         x_github_delivery: str | None = Header(default=None)):
    payload = bytearray()
    async for chunk in request.stream():
        payload.extend(chunk)
        if len(payload) > 256_000:
            raise HTTPException(413, 'Payload too large')
    raw = bytes(payload)
    _verify_signature(raw, x_hub_signature_256)
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(400, 'Malformed JSON') from None
    if not isinstance(data, dict):
        raise HTTPException(422, 'Expected JSON object')
    if not x_github_event:
        raise HTTPException(422, 'Missing event header')
    if x_github_event != 'issues':
        return {'ignored': True}
    if not isinstance(data.get('action'), str):
        raise HTTPException(422, 'Missing issue action')
    if data['action'] not in ('opened', 'reopened'):
        return {'ignored': True}
    try:
        event = IssueEvent.model_validate(data)
        if not event.issue.title.strip():
            raise ValueError()
    except (ValidationError, ValueError):
        raise HTTPException(422, 'Invalid required issue/repository fields') from None
    repository = f'{event.repository.owner.login}/{event.repository.name}'.lower()
    if repository not in settings.repo_allowlist:
        raise HTTPException(403, 'Repository is not allowed')
    if not x_github_delivery or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', x_github_delivery):
        raise HTTPException(422, 'Valid X-GitHub-Delivery required')
    initial = {'issue_id': event.issue.number, 'repo_owner': event.repository.owner.login,
               'repo_name': event.repository.name, 'issue_title': event.issue.title,
               'issue_body': event.issue.body or '', 'analysis': None, 'repo_context': None,
               'debug_result': None, 'fix_result': None, 'pr_url': None, 'issue_comment_url': None,
               'errors': [], 'current_step': 'received', 'disable_llm': settings.disable_llm,
               'dry_run_writes': not settings.live_writes_enabled}
    try:
        run_id, created = Store(settings.database_path).enqueue(
            x_github_delivery, hashlib.sha256(raw).hexdigest(), initial)
    except OperationError:
        raise HTTPException(409, 'Delivery ID already used for different payload') from None
    return {'status': 'accepted' if created else 'duplicate', 'run_id': run_id}
