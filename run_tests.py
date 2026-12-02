#!/usr/bin/env python3
"""CivicShield NG isolated unified test runner.

Always points the application at a disposable SQLite database and upload
directory before importing any backend module. The developer's
`civicshield.db` and `uploads/` are never touched.
"""

import atexit
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

workspace_dir = Path(__file__).resolve().parent
if str(workspace_dir) not in sys.path:
    sys.path.insert(0, str(workspace_dir))

_tmp_root = Path(tempfile.mkdtemp(prefix="civicshield_run_tests_", dir="/tmp"))
(tmp_uploads := _tmp_root / "uploads").mkdir(parents=True, exist_ok=True)
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp_root / 'test.db'}"
os.environ["UPLOAD_DIR"] = str(tmp_uploads)
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("SECRET_KEY", "unit-test-only-secret-key-not-for-production")
os.environ.setdefault("IP_HASH_SALT", "unit-test-only-ip-salt")
# One process shares the in-memory rate limiter across all TestClients; disable
# it here so tests exercise behaviour, not throttling. Production is unaffected
# and throttling is validated independently in validate_phase6.py.
os.environ["RATE_LIMIT_ENABLED"] = "false"

atexit.register(shutil.rmtree, _tmp_root, ignore_errors=True)


if __name__ == "__main__":
    test_dir = workspace_dir / "backend" / "tests"
    suite = unittest.defaultTestLoader.discover(start_dir=str(test_dir), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(f"\nIsolated test DB/updates: {_tmp_root} (removed at exit)")
    sys.exit(0 if result.wasSuccessful() else 1)
