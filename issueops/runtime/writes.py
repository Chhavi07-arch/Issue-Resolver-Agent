"""Persist intent before effects, then reconcile stable GitHub objects on recovery."""

from dataclasses import asdict

from issueops.runtime.store import persist
from issueops.schemas.fix import FixResult
from issueops.tools import github as gh
from issueops.tools.errors import OperationError, PatchError
from issueops.tools.patch_verifier import verify_patch
from issueops.tools.validated_patch import prepare_files


def marker(state):
    if not state.get('run_id'):
        raise OperationError('configuration', 'durable_run_required')
    return f'<!-- issueops-run:{state["run_id"]} -->'


async def prepare_plan(state, fix: FixResult, metadata):
    context = state.get('repo_context') or {}
    originals = context.get('file_snippets') or {}
    if not context.get('base_sha') or not context.get('base_branch'):
        raise PatchError('missing_base_snapshot')
    patched, diffs = prepare_files(fix, originals)
    verification = {}
    for path, content in patched.items():
        result = await verify_patch(path, content)
        verification[path] = asdict(result)
        if not result.passed:
            category = 'verification' if result.outcome == 'inconclusive' else 'patch_validation'
            raise OperationError(category, 'final_verification')
    tag = marker(state)
    plan = {'kind': 'patch', 'base_branch': context['base_branch'], 'base_sha': context['base_sha'],
            'branch': f'issueops/issue-{state["issue_id"]}-{state["run_id"]}',
            'originals': {p: originals[p] for p in patched}, 'files': patched,
            'diffs': diffs, 'verification': verification, 'fix': fix.model_dump(),
            'metadata': {**metadata, 'pr_body': metadata['pr_body'] + '\n\n' + tag,
                         'commit_message': metadata['commit_message'] + '\n\n' + tag}}
    state['write_plan'] = plan
    persist(state)
    return plan


async def prepare_comment(state, body):
    state['write_plan'] = {'kind': 'comment', 'body': body + '\n\n' + marker(state)}
    persist(state)
    return await execute_plan(state)


async def execute_plan(state):
    plan = state['write_plan']
    owner, repo = state['repo_owner'], state['repo_name']
    if state.get('dry_run_writes', True):
        return {'current_step': 'dry_run', 'pr_url': None, 'issue_comment_url': None,
                'write_plan': plan, 'fix_result': {'preview': plan, 'writes_performed': False}}
    gh.assert_write_allowed(owner, repo)
    if plan['kind'] == 'comment':
        comment = await gh.comment_on_issue(owner, repo, state['issue_id'], plan['body'])
        return {'current_step': 'escalated', 'pr_url': None,
                'issue_comment_url': confirmed_url(comment), 'write_plan': plan}
    # Check the target branch has not moved since diagnosis, even during recovery.
    if await gh.branch_sha(owner, repo, plan['base_branch']) != plan['base_sha']:
        raise OperationError('conflict', 'stale_base_snapshot')
    # Revalidate persisted files before every mutation attempt (including recovery).
    for path, content in plan['files'].items():
        if not (await verify_patch(path, content)).passed:
            raise PatchError('recovery_verification')
    await gh.create_branch(owner, repo, plan['base_sha'], plan['branch'])
    await gh.check_branch_provenance(owner, repo, plan['branch'], plan['base_sha'], marker(state))
    for path, content in plan['files'].items():
        await gh.create_or_update_file(owner, repo, path, content, plan['branch'],
                                       plan['metadata']['commit_message'],
                                       original_content=plan['originals'][path])
    pr = await gh.create_draft_pr(owner, repo, plan['metadata']['pr_title'],
                                  plan['metadata']['pr_body'], plan['branch'], plan['base_branch'])
    state['pr_url'] = confirmed_url(pr)
    persist(state)  # Preserve confirmed PR link if the later comment fails.
    body = (f'## IssueOps — draft PR ready for human review\n\n{state["pr_url"]}\n\n'
            f'{plan["fix"]["patch_plan"]}\n\n'
            'Full-file syntax checks passed. Behavioral correctness requires review and tests.\n\n'
            + marker(state))
    comment = await gh.comment_on_issue(owner, repo, state['issue_id'], body)
    return {'current_step': 'completed', 'pr_url': state['pr_url'],
            'issue_comment_url': confirmed_url(comment), 'write_plan': plan,
            'fix_result': {**plan['fix'], 'diffs': plan['diffs'], 'verification': plan['verification'],
                           'branch': plan['branch'], 'writes_performed': True}}


def confirmed_url(data):
    value = data.get('html_url') if isinstance(data, dict) else None
    if not value or not value.startswith('https://github.com/'):
        raise OperationError('upstream', 'missing_confirmed_url', retryable=True)
    return value
