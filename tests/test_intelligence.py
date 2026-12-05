from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from backend.main import create_app
from backend.store import metadata
from backend.security import migrate, bootstrap_admin, users
from backend.auth import migrate_sessions
from backend.login_limits import migrate_login_limits
from backend.evidence_store import migrate as migrate_evidence
from backend.intelligence import snapshot

KEY = 'synthetic-test-signing-key-never-for-production-123'
PASSWORD = 'synthetic-test-password-never-for-production'


def test_authenticated_dashboard(tmp_path):
    engine = create_engine(f'sqlite:///{tmp_path / "intelligence.db"}')
    metadata.create_all(engine)
    migrate(engine); migrate_sessions(engine); migrate_login_limits(engine); migrate_evidence(engine)
    uid = bootstrap_admin(engine, 'admin', PASSWORD)['id']
    try:
        with TestClient(create_app(engine,auth_key=KEY,require_user_auth=True)) as client:
            assert client.get('/api/intelligence').status_code == 401
            token = client.post('/api/auth/login',json={'username':'admin','password':PASSWORD}).json()['access_token']
            headers = {'Authorization':'Bearer '+token}
            for role in ('admin','engineer','viewer'):
                with engine.begin() as conn:
                    conn.execute(update(users).where(users.c.id==uid).values(role=role))
                response = client.get('/api/intelligence',headers=headers)
                assert response.status_code == 200, response.text
                assert response.headers['cache-control'] == 'no-store'
                data = response.json()
                assert data['risk']['P1'] == 6 and data['risk']['tests_excluded'] == 0
                assert data['observations'] == {'passed':0,'failed':0,'skipped':0}
                assert data['flaky_count'] == 0 and data['recent_evidence'] == []
                assert len(data['quality_advisory']['releases']) == 3
                assert all(r['level']=='unknown' for r in data['quality_advisory']['releases'])
            with engine.begin() as conn:
                conn.execute(update(users).where(users.c.id==uid).values(active=False))
            assert client.get('/api/intelligence',headers=headers).status_code == 401
    finally:
        engine.dispose()


def test_disabled_auth_fails_closed(tmp_path):
    engine = create_engine(f'sqlite:///{tmp_path / "disabled.db"}')
    try:
        with TestClient(create_app(engine,require_user_auth=False)) as client:
            assert client.get('/api/intelligence').status_code == 503
    finally:
        engine.dispose()


def test_missing_evidence_table_fails_closed(tmp_path):
    engine = create_engine(f'sqlite:///{tmp_path / "missing.db"}')
    metadata.create_all(engine)
    migrate(engine); migrate_sessions(engine); migrate_login_limits(engine)
    bootstrap_admin(engine, 'admin', PASSWORD)
    try:
        with TestClient(create_app(engine,auth_key=KEY,require_user_auth=True)) as client:
            from backend.evidence_store import evidence
            evidence.drop(engine)
            token = client.post('/api/auth/login',json={'username':'admin','password':PASSWORD}).json()['access_token']
            assert client.get('/api/intelligence',headers={'Authorization':'Bearer '+token}).status_code == 503
    finally:
        engine.dispose()
