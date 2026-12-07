import os
import tempfile
from pathlib import Path

_dir = Path(tempfile.mkdtemp(prefix="kete-test-"))
os.environ["DATABASE_URL"] = f"sqlite:///{_dir / 'kete.db'}"
os.environ["KETE_DATA_DIR"] = str(_dir)
os.environ["KETE_DISABLE_SCHEDULER"] = "1"
os.environ.setdefault("SMTP_HOST", "localhost")
os.environ.setdefault("SMTP_PORT", "1025")

import pytest
from fastapi.testclient import TestClient

from app.db import Base, engine
from app.main import app


@pytest.fixture
def client():
    Base.metadata.drop_all(engine)
    with TestClient(app) as test_client:
        yield test_client
