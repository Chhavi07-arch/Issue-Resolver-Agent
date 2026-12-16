"""Bounded model calls with safe typed errors and explicit structured parsing."""

import asyncio
import json

import httpx
from pydantic import ValidationError

from issueops.config.settings import settings
from issueops.tools.errors import OperationError
from issueops.tools.github import response_error

LLMError = OperationError
_openai_client = None
_gemini_client = None


def _get_openai_client():
    global _openai_client
    if not settings.openai_api_key:
        raise OperationError('authentication', 'model_configuration')
    if _openai_client is None:
        from openai import AsyncOpenAI
        _openai_client = AsyncOpenAI(base_url=settings.openai_base_url,
                                     api_key=settings.openai_api_key, max_retries=0,
                                     timeout=settings.llm_timeout)
    return _openai_client


def _get_gemini_client():
    global _gemini_client
    if not settings.gemini_api_key:
        raise OperationError('authentication', 'model_configuration')
    if _gemini_client is None:
        from google import genai
        from google.genai import types
        _gemini_client = genai.Client(api_key=settings.gemini_api_key, http_options=types.HttpOptions(
            timeout=int(settings.llm_timeout * 1000), retry_options=types.HttpRetryOptions(attempts=1)))
    return _gemini_client


async def _call(prompt):
    if settings.llm_provider == 'openai':
        response = await _get_openai_client().chat.completions.create(
            model=settings.openai_model, messages=[{'role': 'user', 'content': prompt}])
        return response.choices[0].message.content or ''
    if settings.llm_provider == 'gemini':
        response = await _get_gemini_client().aio.models.generate_content(
            model=settings.gemini_model, contents=prompt)
        return response.text or ''
    raise OperationError('configuration', 'model_provider')


async def generate_text(prompt):
    for attempt in range(3):
        try:
            return await asyncio.wait_for(_call(prompt), settings.llm_timeout)
        except OperationError:
            raise
        except Exception as exc:
            response = getattr(exc, 'response', None)
            status = getattr(exc, 'status_code', None) or getattr(exc, 'code', None)
            if isinstance(response, httpx.Response):
                error = response_error(response, 'model_request')
            elif isinstance(status, int):
                error = response_error(httpx.Response(status), 'model_request')
            elif isinstance(exc, (TimeoutError, httpx.RequestError)) or type(exc).__name__ in (
                    'APIConnectionError', 'APITimeoutError'):
                error = OperationError('network', 'model_request', retryable=True)
            else:
                error = OperationError('model', 'model_request')
        if error.category in ("conflict", "not_found"):
            error = OperationError("model", "model_request", status=error.status)
        delay = max(error.retry_after, 2 ** attempt)
        if not error.retryable or attempt == 2 or delay > settings.max_inline_backoff:
            raise error from None
        await asyncio.sleep(delay)


async def generate_structured(prompt, response_model):
    schema = json.dumps(response_model.model_json_schema())
    instruction = '\nReturn only JSON matching this schema:\n' + schema
    for attempt in range(2):
        raw = (await generate_text(prompt + instruction)).strip()
        if raw.startswith('```'):
            raw = '\n'.join(raw.splitlines()[1:-1])
        try:
            return response_model.model_validate(json.loads(raw))
        except (ValueError, ValidationError):
            instruction += '\nPrevious output was invalid. Return a JSON object conforming to the schema.'
    raise OperationError('model', 'structured_output')
