"""Safe, typed operational failures. Never include provider response bodies."""

GUIDANCE = {
    'authentication': 'Replace or renew the credential, then explicitly retry the run.',
    'permission': 'Grant the required repository permissions, then explicitly retry.',
    'not_found': 'Check repository/ref/path and token visibility (GitHub may hide private resources).',
    'rate_limit': 'Wait for the provider retry window; recovery is bounded.',
    'network': 'Check connectivity; recovery reconciles remote effects before writing again.',
    'upstream': 'Check provider availability; retry after the bounded backoff.',
    'model': 'Inspect model configuration or structured-output schema; no patch was trusted.',
    'patch_validation': 'Review the proposed patch and base snapshot; submit a new issue event after correction.',
    'verification': 'Add a trusted verifier for this language; no GitHub mutation is permitted.',
    'conflict': 'Inspect existing remote operations; do not delete or overwrite them blindly.',
    'configuration': 'Configure a signing secret, allowlist, durable store, and required credentials.',
    'input': 'Correct required input fields before submitting a new delivery.',
    'internal': 'Inspect local diagnostics before explicitly retrying.',
}


class OperationError(Exception):
    def __init__(self, category: str, stage: str, *, retryable: bool = False,
                 retry_after: float = 0, status: int | None = None):
        self.category = category
        self.stage = stage
        self.retryable = retryable
        self.retry_after = retry_after
        self.status = status
        super().__init__(f'{stage}: {category}')

    def report(self) -> dict:
        return {'category': self.category, 'stage': self.stage,
                'retryable': self.retryable, 'retry_after': self.retry_after,
                'http_status': self.status, 'guidance': GUIDANCE[self.category]}


class PatchError(OperationError):
    def __init__(self, stage: str):
        super().__init__('patch_validation', stage)
