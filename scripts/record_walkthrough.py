"""Read-only evidence walkthrough suitable for an actual terminal recording."""
import json
import subprocess
import sys
import time
from pathlib import Path


def show(label, command):
    print('\n' + label, flush=True)
    print('$ ' + ' '.join(command), flush=True)
    result = subprocess.run(command, check=False)
    if result.returncode:
        raise SystemExit(result.returncode)
    time.sleep(2)


show('LOCAL regression tests: these same assertions failed against the original commit.',
     [sys.executable, '-m', 'pytest', '-q', 'tests/test_original_regressions.py'])
show('SIMULATED integrations: recovery after accepted writes lose their response; permission failure.',
     [sys.executable, '-m', 'pytest', '-q', 'tests/test_workflow_recovery.py',
      '-k', 'lost_write_response or permission_failure'])
show('LIVE GitHub read: generated draft PR. Local receiver, deterministic diagnosis; no live LLM claim.',
     ['gh', 'pr', 'view', '15', '--repo', 'Chhavi07-arch/issueops-sandbox',
      '--json', 'url,state,isDraft,baseRefName,headRefName'])
show('LIVE GitHub read: actual proposed patch.',
     ['gh', 'pr', 'diff', '15', '--repo', 'Chhavi07-arch/issueops-sandbox'])
evidence = json.loads(Path('evidence/live-demo.json').read_text())
print('\nRECORDED LIVE RUN REPORT (captured during the run; no new writes in this walkthrough):', flush=True)
print(json.dumps({k: evidence[k] for k in ('evidence_type', 'issue_url', 'duplicate_response', 'diagnosis',
                                           'main_modified', 'hosted_webhook_verified')}, indent=2), flush=True)
time.sleep(3)
show('LOCAL controlled fixture checks: before bug, corrected last item, empty input contract.',
     [sys.executable, '-m', 'scripts.fixture_check'])
print('\nLimitations: Azure model hostname failed DNS; existing ngrok endpoint is offline.\n'
      'Syntax validation does not establish general behavioral correctness. All PRs require human review.', flush=True)
time.sleep(3)
