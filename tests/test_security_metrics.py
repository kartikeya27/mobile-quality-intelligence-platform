import pytest
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from backend.observability import install_metrics

@pytest.fixture
def engine(tmp_path):
    e = create_engine(f"sqlite:///{tmp_path / 'security.db'}")
    with e.begin() as c:
        for ddl in ["CREATE TABLE security_audit_events(action TEXT, actor_id TEXT)", "CREATE TABLE security_users(id TEXT, active BOOLEAN)", "CREATE TABLE security_sessions(user_id TEXT, revoked_at TEXT, expires_at TEXT)", "CREATE TABLE security_oidc_logout_receipts(receipt_key TEXT)"]:
            c.execute(text(ddl))
        c.execute(text("INSERT INTO security_audit_events VALUES ('auth.oidc_mfa','private-user'),('unknown-private-action','private-user'),('auth.oidc_mfa','another-user')"))
        c.execute(text("INSERT INTO security_users VALUES ('private-user',1),('disabled',0)"))
        c.execute(text("INSERT INTO security_sessions VALUES ('private-user',NULL,'2099-01-01'),('private-user','2020-01-01','2099-01-01'),('private-user',NULL,'2020-01-01'),('disabled',NULL,'2099-01-01')"))
        c.execute(text("INSERT INTO security_oidc_logout_receipts VALUES ('private-receipt')"))
    yield e
    e.dispose()

def app_for(engine=None):
    app=FastAPI()
    @app.get('/api/auth/oidc/callback')
    def callback(fail: bool=False):
        return RedirectResponse('/?sso=failed' if fail else '/',status_code=303)
    install_metrics(app, security_engine=engine)
    return app

def test_aggregate_and_privacy(engine):
    c=TestClient(app_for(engine)); m=c.get('/metrics').text
    assert 'mqi_security_db_collect_success 1.0' in m
    assert 'mqi_security_audit_events{action="auth.oidc_mfa"} 2.0' in m
    assert 'mqi_security_audit_events{action="auth.login_failed"} 0.0' in m
    for state in ('active','expired','revoked','inactive_user'):
        assert f'mqi_security_sessions{{state="{state}"}} 1.0' in m
    assert 'mqi_security_logout_receipts 1.0' in m
    assert all(x not in m for x in ('private-user','another-user','private-receipt','unknown-private-action'))

def test_db_failure_is_not_zero(engine):
    with engine.begin() as c: c.execute(text('DROP TABLE security_sessions'))
    m=TestClient(app_for(engine)).get('/metrics').text
    assert 'mqi_security_db_collect_success 0.0' in m
    assert 'mqi_security_sessions{' not in m
    assert 'mqi_security_audit_events{' not in m

def test_callback_redirects_no_secrets():
    c=TestClient(app_for(),follow_redirects=False)
    c.get('/api/auth/oidc/callback?code=private-code'); c.get('/api/auth/oidc/callback?fail=true&code=private-code')
    m=c.get('/metrics').text
    assert 'mqi_oidc_callback_total{outcome="success"} 1.0' in m
    assert 'mqi_oidc_callback_total{outcome="failure"} 1.0' in m
    assert 'private-code' not in m

def test_disabled_mode():
    m=TestClient(app_for()).get('/metrics').text
    assert 'mqi_security_db_collect_success' not in m
