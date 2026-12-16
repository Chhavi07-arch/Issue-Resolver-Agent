"""Read-only replay of confirmed real-webhook evidence and live GitHub objects."""
import json
import subprocess
import sys
import time
from pathlib import Path


def show(label, command):
    print('\n' + label, flush=True)
    print('$ ' + ' '.join(command), flush=True)
    subprocess.run(command, check=True)
    time.sleep(2)


show('LOCAL: final regression suite (external network blocked; model/GitHub fixtures simulated).',
     [sys.executable, '-m', 'pytest', '-q'])
evidence = json.loads(Path('evidence/live-webhook-demo.json').read_text())
print('\nACTUAL GITHUB WEBHOOK RECEIPTS, captured from GitHub API:', flush=True)
print(json.dumps({k: evidence[k] for k in ('evidence_type', 'issue_url', 'original_receipt',
    'redelivery_receipt', 'durable_job_count', 'matching_pr_count', 'matching_comment_count', 'main_unchanged')}, indent=2), flush=True)
time.sleep(4)
show('LIVE READ: draft PR created by the actual GitHub-delivered webhook.',
     ['gh', 'pr', 'view', '17', '--repo', 'Chhavi07-arch/issueops-sandbox',
      '--json', 'url,isDraft,state,baseRefName'])
show('LIVE READ: generated diff.',
     ['gh', 'pr', 'diff', '17', '--repo', 'Chhavi07-arch/issueops-sandbox'])
show('SIMULATED failures: injected permission denial and rejected invalid patch; zero live writes.',
     [sys.executable, '-m', 'scripts.demo_simulated'])
print('\nNo live LLM claim: configured Azure hostname failed DNS. The temporary public receiver is not a permanent deployment.', flush=True)
time.sleep(3)
