from fastapi.testclient import TestClient
from backend.main import create_app
from test_auth_sessions import engine, ready, KEY, PASSWORD


def test_fresh_intelligence_startup(ready):
    e, uid = ready

    # Security foundation is initialized by the existing fixture.
    # Intelligence tables must be initialized by application startup.

    for attempt in range(2):
        with TestClient(create_app(
            e, auth_key=KEY, require_user_auth=True
        )) as client:
            assert client.get("/api/intelligence").status_code == 401

            login = client.post("/api/auth/login", json={
                "username": "admin",
                "password": PASSWORD
            })

            assert login.status_code == 200

            response = client.get("/api/intelligence", headers={
                "Authorization": "Bearer " + login.json()["access_token"]
            })

            assert response.status_code == 200
            data = response.json()

            assert data["evidence_records"] == 0
            assert data["recent_evidence"] == []
            assert data["observations"] == {
                "passed": 0, "failed": 0, "skipped": 0
            }
