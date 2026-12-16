"""Parse full files without executing repository code. Syntax is not correctness."""

import ast
import json
from dataclasses import dataclass
from pathlib import PurePosixPath


@dataclass
class VerificationResult:
    passed: bool
    method: str
    detail: str
    outcome: str = 'passed'


async def verify_patch(path: str, patched_content: str, repo_root=None) -> VerificationResult:
    suffix = PurePosixPath(path).suffix.lower()
    method = {'.py': 'python_ast', '.json': 'json_parse'}.get(suffix)
    if method is None:
        return VerificationResult(False, 'unsupported', 'No trusted parser configured', 'inconclusive')
    try:
        if suffix == '.py':
            ast.parse(patched_content)
        else:
            json.loads(patched_content)
    except (SyntaxError, ValueError, RecursionError):
        return VerificationResult(False, method, 'Full file syntax rejected', 'failed')
    return VerificationResult(True, method, 'Syntax passed; behavioral correctness unverified')
