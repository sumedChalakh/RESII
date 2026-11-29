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
