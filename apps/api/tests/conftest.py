import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TEST_DB_PATH = Path(__file__).resolve().parents[1] / "test_tenderai.db"

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{TEST_DB_PATH}")
os.environ.setdefault("ALLOWED_HOSTS", "testserver,localhost,127.0.0.1")
os.environ.setdefault("ENABLE_API_DOCS", "true")
os.environ.setdefault("CORS_ALLOW_CREDENTIALS", "false")
os.environ.setdefault("SEED_CSV_PATH", "../../dryrun0/cppp_enriched_latest_tenders.csv")
os.environ["OPENAI_API_KEY"] = ""


@pytest.fixture()
def client() -> TestClient:
    if TEST_DB_PATH.exists():
        TEST_DB_PATH.unlink()

    from app.core.config import get_settings
    from app.db.session import engine
    from app.main import create_app

    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client

    engine.dispose()
    if TEST_DB_PATH.exists():
        TEST_DB_PATH.unlink()
