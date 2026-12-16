"""Start the real app lifespan in isolation; no repository/model network calls."""
import os
import tempfile

os.environ['ISSUEOPS_ENV_FILE'] = '/dev/null'
os.environ['LIVE_WRITES_ENABLED'] = 'false'
os.environ['OMIUM_API_KEY'] = ''

from fastapi.testclient import TestClient  # noqa: E402
from issueops.app.main import app  # noqa: E402
from issueops.config.settings import settings  # noqa: E402

with tempfile.TemporaryDirectory() as directory:
    settings.database_path = directory + '/smoke.sqlite3'
    with TestClient(app) as client:
        assert client.get('/health').status_code == 200
        # No signing secret or allowlist: startup is safe and readiness fails closed.
        settings.github_webhook_secret = ''
        assert client.get('/ready').status_code == 503
print('PASS: application startup, health, fail-closed readiness, and shutdown')
