from unittest.mock import AsyncMock

import pytest

from issueops.agents import fix_pr
from issueops.config.settings import settings
from issueops.runtime.writes import prepare_plan
from issueops.schemas.fix import FileEdit, FixResult
from issueops.tools import github as gh
from issueops.tools.errors import OperationError
from issueops.tools.patch_verifier import verify_patch
from issueops.tools.validated_patch import prepare_files

META = dict(branch='ignored', pr_title='fix fixture', pr_body='fixture', commit_message='fixture')


def edit(find='a = 1', replace='a = 2', path='app.py'):
    return FileEdit(path=path, change_summary='fixture', find_snippet=find, replace_with=replace)


def fix(edits):
    return FixResult(patch_plan='Fixture change', confidence=.9, ready_for_pr=True,
                     files_to_modify=list(dict.fromkeys(e.path for e in edits)), proposed_edits=edits)


async def test_cumulative_same_file_edits(state):
    plan = await prepare_plan(state, fix([edit(), edit('b = 1', 'b = 2')]), META)
    assert plan['files'] == {'app.py': 'a = 2\nb = 2\n'}
    assert '+a = 2' in plan['diffs']['app.py'] and '+b = 2' in plan['diffs']['app.py']


async def test_failed_verification_blocks_all_mutations(state, monkeypatch):
    calls = [AsyncMock() for _ in range(4)]
    for name, call in zip(('create_branch', 'create_or_update_file', 'create_draft_pr', 'comment_on_issue'), calls):
        monkeypatch.setattr(gh, name, call)
    state['dry_run_writes'] = False
    with pytest.raises(OperationError, match='patch_validation'):
        await fix_pr._execute_writes(state, fix([edit(replace='a = (')]), {}, META)
    for call in calls:
        call.assert_not_awaited()


async def test_every_file_validated_before_any_write(state, monkeypatch):
    state['repo_context']['file_snippets']['second.py'] = 'b = 1\n'
    write = AsyncMock()
    monkeypatch.setattr(gh, 'create_branch', write)
    with pytest.raises(OperationError):
        await fix_pr._execute_writes(state, fix([edit(), edit('b = 1', 'b = (', 'second.py')]), {}, META)
    write.assert_not_awaited()


@pytest.mark.parametrize('edits,base', [
    ([edit()], 'a = 1\na = 1\n'),
    ([edit('missing', 'x')], 'a = 1\n'),
    ([edit(), edit('1', '2')], 'a = 1\n'),
    ([edit(path='../app.py')], 'a = 1\n'),
    ([edit(path='.github/workflows/test.yml')], 'a = 1\n'),
    ([edit(replace='a = 1')], 'a = 1\n'),
])
def test_reject_ambiguous_stale_overlapping_out_of_scope_and_noop(edits, base):
    with pytest.raises(OperationError):
        prepare_files(fix(edits), {e.path: base for e in edits})


async def test_unsupported_and_indented_python_do_not_pass():
    unsupported = await verify_patch('app.ts', 'const x = ;')
    assert not unsupported.passed and unsupported.outcome == 'inconclusive'
    assert not (await verify_patch('app.py', '    x = 1\n')).passed


async def test_dry_run_has_no_urls_or_writes(state, monkeypatch):
    call = AsyncMock(side_effect=AssertionError('no writes'))
    monkeypatch.setattr(gh, '_write', call)
    result = await fix_pr._execute_writes(state, fix([edit()]), {}, META)
    assert result['current_step'] == 'dry_run'
    assert result['pr_url'] is None and result['issue_comment_url'] is None
    call.assert_not_awaited()


async def test_live_flag_and_allowlist_required():
    with pytest.raises(OperationError, match='permission'):
        gh.assert_write_allowed('Chhavi07-arch', 'issueops-sandbox')
    settings.live_writes_enabled = True
    with pytest.raises(OperationError, match='permission'):
        gh.assert_write_allowed('someone', 'production')
