import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="hub-test-")
os.environ["HUB_DB_PATH"] = str(Path(_tmp) / "test.sqlite3")
os.environ["HUB_UPLOAD_DIR"] = str(Path(_tmp) / "uploads")
os.environ["HUB_MEDIA_DIR"] = str(Path(_tmp) / "media")
os.environ["HUB_ADMIN_EMAIL"] = "owner@test.local"
os.environ["HUB_ADMIN_PASSWORD"] = "test-owner-pass-1"
os.environ["HUB_SUPPLIER_EMAIL"] = "supplier@test.local"
os.environ["HUB_SUPPLIER_PASSWORD"] = "test-supplier-pass-1"
for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_WEBHOOK_SECRET"):
    os.environ[k] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """All TestClients share one fake IP; reset the in-memory limiter so the suite doesn't trip the real 120 writes/min cap."""
    from app import security
    security._buckets.clear()
    yield
