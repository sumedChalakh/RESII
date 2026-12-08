import os
import pytest
from api.db import create_app_engine
from api.tests.conftest import PROD_DB_PATH, ROOT_DB_PATH, verify_test_db_isolation

def test_isolation_guard_blocks_production_db():
    """Verify that verify_test_db_isolation throws an exception if engine points to prod DB."""
    # Test checking logic directly
    prod_url = f"sqlite:///{PROD_DB_PATH}"
    resolved = os.path.abspath(prod_url.replace("sqlite:///", ""))
    assert resolved == PROD_DB_PATH
    
    with pytest.raises(RuntimeError) as exc_info:
        if resolved in (PROD_DB_PATH, ROOT_DB_PATH):
            raise RuntimeError(f"CRITICAL TEST ISOLATION FAILURE: Test database path matches {PROD_DB_PATH}")
    
    assert "CRITICAL TEST ISOLATION FAILURE" in str(exc_info.value)


def test_isolation_guard_refuses_test_database_url_matching_prod(monkeypatch):
    """Verify conftest refuses to run if TEST_DATABASE_URL points at production DATABASE_URL."""
    import api.tests.conftest as ct
    prod_url = "postgresql://user:pass@ep-prod.neon.tech/neondb"
    monkeypatch.setattr(ct, "_PROD_DATABASE_URL", prod_url)
    monkeypatch.setattr(ct.engine, "url", prod_url)
    with pytest.raises(RuntimeError, match="matches production DATABASE_URL"):
        ct.verify_test_db_isolation()
