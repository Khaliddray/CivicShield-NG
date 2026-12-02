"""Isolation fixture: every test run uses a disposable DB and upload directory.

This module is imported by pytest *before* any test module, so the environment
variables below are in place when `backend.app.core.config.settings` is first
constructed. `run_tests.py` applies the same setup for plain unittest runs.

Nothing here reads, writes or deletes the developer's `civicshield.db` or
`uploads/` directory.
"""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="civicshield_test_", dir="/tmp"))
_UPLOADS = _TMP_ROOT / "uploads"
_UPLOADS.mkdir(parents=True, exist_ok=True)

os.environ["DATABASE_URL"] = f"sqlite:///{_TMP_ROOT / 'test.db'}"
os.environ["UPLOAD_DIR"] = str(_UPLOADS)
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("DEBUG", "false")
os.environ.setdefault("SECRET_KEY", "unit-test-only-secret-key-not-for-production")
os.environ.setdefault("IP_HASH_SALT", "unit-test-only-ip-salt")
os.environ.setdefault("VOICE_STT_PROVIDER", "local_demo")
os.environ.setdefault("VOICE_TTS_PROVIDER", "browser")
# The in-memory rate limiter is per-process and shared by every TestClient in
# this suite. Production hardening stays enabled; isolated tests disable it so
# a hundred logins from `testclient` do not produce artificial 429 responses.
# Rate-limit behaviour itself is validated separately in validate_phase6.py.
os.environ["RATE_LIMIT_ENABLED"] = "false"


@atexit.register
def _remove_temp_root():
    shutil.rmtree(_TMP_ROOT, ignore_errors=True)
