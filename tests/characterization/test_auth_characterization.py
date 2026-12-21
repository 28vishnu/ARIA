"""Characterization of owner-session auth enforcement on protected routes."""
from fastapi.testclient import TestClient

import main


def test_protected_routes_reject_unauthenticated_requests(clean_env):
    client = TestClient(main.app)
    for method, path in [
        ("POST", "/chat"),
        ("POST", "/app/command"),
        ("GET", "/app/notifications"),
        ("POST", "/app/change-password"),
        ("GET", "/jarvis/status"),
        ("GET", "/workspace/overview"),
        ("GET", "/ai/providers/status"),
        ("GET", "/integrations/status"),
        ("GET", "/gmail/status"),
        ("GET", "/calendar/status"),
        ("GET", "/drive/status"),
        ("GET", "/github/account/status"),
    ]:
        resp = client.request(method, path)
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"
        assert resp.headers.get("WWW-Authenticate") == "Bearer"


def test_protected_route_rejects_invalid_bearer_token(clean_env):
    client = TestClient(main.app)
    resp = client.post(
        "/chat",
        json={"message": "hello", "session_id": "s1"},
        headers={"Authorization": "Bearer not-a-real-token"},
    )
    assert resp.status_code == 401


def test_public_health_and_root_do_not_require_auth(clean_env):
    client = TestClient(main.app)
    assert client.get("/").status_code == 200
    assert client.get("/health").status_code == 200


def test_owner_login_response_model_matches_original_contract():
    import api.auth as auth_module

    assert main.OwnerLoginResponse is auth_module.OwnerLoginResponse
    assert main.OwnerLoginRequest is auth_module.OwnerLoginRequest
    assert main.ChangePasswordRequest is auth_module.ChangePasswordRequest
    assert main.APP_TOKEN_TTL_SECONDS == auth_module.APP_TOKEN_TTL_SECONDS
    assert set(main.OwnerLoginResponse.model_fields.keys()) == {
        "access_token",
        "token_type",
        "expires_in",
    }
    resp = main.OwnerLoginResponse(access_token="tok-123")
    assert resp.model_dump() == {
        "access_token": "tok-123",
        "token_type": "Bearer",
        "expires_in": main.APP_TOKEN_TTL_SECONDS,
    }


def test_owner_login_and_change_password_flow(clean_env):
    class FakeCollection:
        def __init__(self):
            self.docs = {}

        async def find_one(self, query):
            return self.docs.get(query.get("_id"))

        async def update_one(self, query, update, upsert=False):
            key = query.get("_id")
            doc = dict(self.docs.get(key) or ({"_id": key} if upsert else {}))
            for k, v in (update.get("$set") or {}).items():
                doc[k] = v
            self.docs[key] = doc

    fake_col = FakeCollection()
    clean_env.setenv(main.OWNER_ID_ENV, "123456")
    clean_env.setenv(main.OWNER_SECRET_ENV, "initial-secret-123")
    clean_env.setenv(main.TOKEN_SECRET_ENV, "x" * 40)
    clean_env.setattr(main, "_security_collection", lambda req: fake_col)

    client = TestClient(main.app)
    login = client.post(
        "/app/login",
        json={"telegram_id": "123456", "secret": "initial-secret-123", "device_id": "dev-1"},
    )
    assert login.status_code == 200
    body = login.json()
    assert set(body.keys()) == {"access_token", "token_type", "expires_in"}
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == main.APP_TOKEN_TTL_SECONDS
    token = body["access_token"]

    changed = client.post(
        "/app/change-password",
        json={"current_password": "initial-secret-123", "new_password": "new-password-456"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert changed.status_code == 200
    assert changed.json()["success"] is True

    # Old token is revoked after token_version bump.
    revoked = client.post(
        "/app/change-password",
        json={"current_password": "new-password-456", "new_password": "another-password-789"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert revoked.status_code == 401



def test_phase5_memory_and_research_routes_require_owner_auth(clean_env):
    client = TestClient(main.app)
    for method, path in [
        ("GET", "/memory/typed"),
        ("POST", "/memory/typed"),
        ("GET", "/memory/typed/export"),
        ("POST", "/memory/consolidate"),
        ("POST", "/research/query"),
        ("POST", "/research/verify"),
        ("GET", "/knowledge/status"),
    ]:
        resp = client.request(method, path)
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"


def test_phase6_event_routes_require_owner_auth(clean_env):
    client = TestClient(main.app)
    for method, path in [
        ("POST", "/events/ingest"), ("GET", "/events"), ("GET", "/events/status"), ("POST", "/events/process"),
        ("GET", "/events/insights"), ("PUT", "/events/settings"), ("GET", "/events/rules"), ("POST", "/events/rules"),
        ("GET", "/events/monitors"), ("POST", "/events/monitors"),
    ]:
        resp = client.request(method, path)
        assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"
