import pytest
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from sqlalchemy import select
from backend import login_limits as limits
from backend.main import create_app
from backend.security import status
from test_auth_sessions import engine, ready, KEY, PASSWORD


def test_login_limit_lifecycle(ready, monkeypatch):
    e, _ = ready
    monkeypatch.setattr(limits, 'ACCOUNT_LIMIT', 3)
    monkeypatch.setattr(limits, 'GLOBAL_LIMIT', 10)
    clock = [12001]
    monkeypatch.setattr(limits, '_now', lambda: clock[0])
    limits.migrate_login_limits(e)
    assert status(e)['schema_versions'] == [1, 2, 3]
    with TestClient(create_app(e, auth_key=KEY, require_user_auth=True)) as c:
        def attempt(name, password='incorrect-password'):
            return c.post('/api/auth/login', json={'username': name, 'password': password})
        for name in ('admin', 'ADMIN', 'Admin'):
            assert attempt(name).status_code == 401
        blocked = attempt('admin', PASSWORD)
        assert blocked.status_code == 429
        assert blocked.headers['retry-after'] == '59'
        assert 'no-store' in blocked.headers['cache-control']
        for _ in range(3):
            assert attempt('unknown').status_code == 401
        assert attempt('unknown').status_code == 429
        assert c.get('/api/health').status_code == 200
        clock[0] += 60
        # Check admission directly because JWT tests use real datetime.
        assert limits.admit_login(e, 'admin', KEY) == 0
        assert attempt('admin', PASSWORD).status_code == 200


def test_global_limit_shared_and_atomic(ready, monkeypatch):
    e, _ = ready
    monkeypatch.setattr(limits, 'ACCOUNT_LIMIT', 3)
    monkeypatch.setattr(limits, 'GLOBAL_LIMIT', 5)
    monkeypatch.setattr(limits, '_now', lambda: 12001)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda i: limits.admit_login(e, f'user{i}', KEY), range(12)))
    assert results.count(0) == 5
    assert results.count(59) == 7
    with e.connect() as conn:
        rows = conn.execute(select(limits.counters)).mappings().all()
    assert len(rows) == 6
    assert all(row['scope']=='global' or row['scope'].startswith('account:') for row in rows)
