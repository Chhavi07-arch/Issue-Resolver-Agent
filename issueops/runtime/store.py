"""SQLite job journal. Keep its volume private and persistent across restarts."""

import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from issueops.tools.errors import OperationError


class Store:
    def __init__(self, path: str):
        self.path = str(Path(path).resolve())
        Path(self.path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('''CREATE TABLE IF NOT EXISTS jobs (
                run_id TEXT PRIMARY KEY, delivery TEXT UNIQUE NOT NULL,
                digest TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL, error TEXT, next_at REAL NOT NULL DEFAULT 0,
                created_at REAL NOT NULL, updated_at REAL NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY, run_id TEXT, stage TEXT, outcome TEXT,
                category TEXT, timestamp REAL)''')
        os.chmod(self.path, 0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def enqueue(self, delivery: str, digest: str, state: dict) -> tuple[str, bool]:
        run_id = uuid.uuid4().hex
        state = {**state, 'run_id': run_id, 'store_path': self.path}
        now = time.time()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM jobs WHERE delivery=?', (delivery,)).fetchone()
            if row:
                if row['digest'] != digest:
                    raise OperationError('conflict', 'delivery_payload_mismatch')
                return row['run_id'], False
            db.execute('INSERT INTO jobs (run_id,delivery,digest,status,state,created_at,updated_at) '
                       'VALUES (?,?,?,\'pending\',?,?,?)',
                       (run_id, delivery, digest, json.dumps(state), now, now))
        return run_id, True

    def get(self, run_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM jobs WHERE run_id=?', (run_id,)).fetchone()
        if not row:
            raise KeyError(run_id)
        result = dict(row)
        result['state'] = json.loads(result['state'])
        result['error'] = json.loads(result['error']) if result['error'] else None
        return result

    def claim(self, max_attempts):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT run_id FROM jobs WHERE status='pending' AND next_at<=? "
                             'AND attempts<? ORDER BY created_at LIMIT 1',
                             (time.time(), max_attempts)).fetchone()
            if not row:
                return None
            db.execute("UPDATE jobs SET status='running', attempts=attempts+1, updated_at=? WHERE run_id=?",
                       (time.time(), row['run_id']))
        return self.get(row['run_id'])

    def checkpoint(self, run_id, state):
        with self.connect() as db:
            db.execute('UPDATE jobs SET state=?,updated_at=? WHERE run_id=?',
                       (json.dumps(state), time.time(), run_id))

    def event(self, run_id, stage, outcome, category=None):
        with self.connect() as db:
            db.execute('INSERT INTO events(run_id,stage,outcome,category,timestamp) VALUES (?,?,?,?,?)',
                       (run_id, stage, outcome, category, time.time()))

    def finish(self, run_id, *, error=None, max_attempts=3):
        job = self.get(run_id)
        retry = bool(error and error.retryable and job['attempts'] < max_attempts)
        status = 'pending' if retry else 'failed' if error else 'succeeded'
        delay = max(error.retry_after, 2 ** job['attempts']) if error else 0
        with self.connect() as db:
            db.execute('UPDATE jobs SET status=?,error=?,next_at=?,updated_at=? WHERE run_id=?',
                       (status, json.dumps(error.report()) if error else None,
                        time.time() + delay, time.time(), run_id))
        self.event(run_id, error.stage if error else 'complete', status,
                   error.category if error else None)

    def recover(self, max_attempts):
        # Only called while holding the process-wide worker file lock.
        with self.connect() as db:
            db.execute("UPDATE jobs SET status=CASE WHEN attempts<? THEN 'pending' ELSE 'failed' END, "
                       "error=?,updated_at=? WHERE status='running'",
                       (max_attempts, json.dumps(OperationError('network', 'interrupted', retryable=True).report()),
                        time.time()))

    def retry(self, run_id, max_attempts):
        with self.connect() as db:
            changed = db.execute("UPDATE jobs SET status='pending', next_at=0 WHERE run_id=? "
                                 "AND status='failed' AND attempts<?", (run_id, max_attempts)).rowcount
        if not changed:
            raise OperationError('conflict', 'retry_unavailable_or_exhausted')

    def report(self, run_id):
        job = self.get(run_id)
        state = job['state']
        with self.connect() as db:
            events = [dict(r) for r in db.execute(
                'SELECT stage,outcome,category,timestamp FROM events WHERE run_id=? ORDER BY id', (run_id,))]
        return {'run_id': run_id, 'delivery_id': job['delivery'], 'status': job['status'],
                'attempts': job['attempts'], 'stage': state.get('current_step'),
                'dry_run': state.get('dry_run_writes', True), 'error': job['error'],
                'diagnosis_source': (state.get('debug_result') or {}).get('source'),
                'validation': (state.get('write_plan') or {}).get('verification'),
                'pr_url': state.get('pr_url'), 'issue_comment_url': state.get('issue_comment_url'),
                'events': events}


def persist(state):
    if not state.get('run_id') or not state.get('store_path'):
        raise OperationError('configuration', 'durable_run_required')
    Store(state['store_path']).checkpoint(state['run_id'], state)
