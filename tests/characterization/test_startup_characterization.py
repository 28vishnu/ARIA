"""Characterization of startup, /health and /ready with an EMPTY configuration."""
from fastapi.testclient import TestClient

import main


def test_startup_and_health_without_any_config(clean_env):
    with TestClient(main.app) as c:
        r = c.get("/health")
        assert r.status_code == 200
        assert r.json()["live"] is True
        assert main.app.state.registry is not None


def test_ready_is_200_without_mongo_and_reports_honestly(clean_env):
    """Fixed in Phase 3: SQLite-backed MemoryEngine makes the service ready without Mongo."""
    with TestClient(main.app) as c:
        r = c.get("/ready")
        body = r.json()
        assert r.status_code == 200, body
        assert body["ready"] is True
        assert body["missing_required_services"] == []
        # Honest: Mongo is NOT reachable and the report says so.
        assert body["checks"]["mongodb_reachable"] is False
