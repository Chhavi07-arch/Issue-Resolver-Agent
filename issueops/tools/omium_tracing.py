"""Compatibility hooks. Remote payload tracing is disabled in the reliability demo.

Run/stage/outcome events live in the private SQLite journal. These wrappers never
export issue text, source code, credentials, or model prompts to a tracing service.
"""


def trace(name=None):
    return lambda function: function


async def checkpoint(name):
    return None


def init_omium(*args, **kwargs):
    return None


async def create_run(*args, **kwargs):
    return None
