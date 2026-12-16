"""Strict cumulative edits against one immutable snapshot; no fuzzy matching."""

import difflib
from pathlib import PurePosixPath

from issueops.schemas.fix import FixResult
from issueops.tools.errors import PatchError
from issueops.tools.patch_validator import diff_size_ok


def safe_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    return bool(parts) and not path.startswith('/') and '\\' not in path and all(
        part not in ('.', '..') and not part.startswith('.') for part in parts
    ) and str(PurePosixPath(path)) == path


def prepare_files(fix: FixResult, originals: dict[str, str]) -> tuple[dict, dict]:
    paths = {e.path for e in fix.proposed_edits}
    if not paths or paths != set(fix.files_to_modify) or len(paths) > 2:
        raise PatchError('patch_scope')
    if len(fix.proposed_edits) > 20:
        raise PatchError('edit_limit')
    patched, diffs = {}, {}
    for path in sorted(paths):
        if not safe_path(path) or path not in originals:
            raise PatchError('patch_scope')
        original = originals[path]
        if len(original) > 200_000:
            raise PatchError('file_size')
        spans = []
        for edit in (e for e in fix.proposed_edits if e.path == path):
            needle = edit.find_snippet
            if not needle or original.count(needle) != 1 or needle == edit.replace_with:
                raise PatchError('ambiguous_or_stale_edit')
            start = original.index(needle)
            spans.append((start, start + len(needle), edit.replace_with))
        spans.sort()
        if any(left[1] > right[0] for left, right in zip(spans, spans[1:])):
            raise PatchError('overlapping_edits')
        content = original
        for start, end, replacement in reversed(spans):
            content = content[:start] + replacement + content[end:]
        diff = ''.join(difflib.unified_diff(original.splitlines(True), content.splitlines(True),
                                            fromfile=f'a/{path}', tofile=f'b/{path}'))
        if not diff or not diff_size_ok(diff)[0]:
            raise PatchError('diff_size')
        patched[path], diffs[path] = content, diff
    return patched, diffs
