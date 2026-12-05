import os
from uuid import uuid4
from datetime import timedelta
import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.schema import CreateSchema, DropSchema
from backend.security import migrate, bootstrap_admin, users, audit_events, status, utcnow
from backend.auth import migrate_sessions, sessions, COOKIE, ISSUER, AUDIENCE
from backend.main import create_app
from backend.login_limits import migrate_login_limits

KEY='local-test-signing-key-not-for-deployment-0123456789'
PASSWORD='local-test-password-not-for-deployment'

@pytest.fixture(params=['sqlite','postgresql'])
def engine(request,tmp_path):
    if request.param=='sqlite':
        e=create_engine(f'sqlite:///{tmp_path / "auth.db"}')
        try: yield e
        finally: e.dispose()
    else:
        url=os.getenv('TEST_DATABASE_URL')
        if not url: pytest.skip('Dedicated PostgreSQL test database not configured')
        base=create_engine(url)
        if base.dialect.name!='postgresql' or base.url.database!='quality_test':
            base.dispose(); pytest.fail('Requires dedicated quality_test database')
        schema='auth_test_'+uuid4().hex
        with base.begin() as conn: conn.execute(CreateSchema(schema))
        try: yield base.execution_options(schema_translate_map={None:schema})
        finally:
            with base.begin() as conn: conn.execute(DropSchema(schema,cascade=True))
            base.dispose()

@pytest.fixture
def ready(engine):
    migrate(engine); migrate_sessions(engine); migrate_sessions(engine)
    migrate_login_limits(engine)
    uid=bootstrap_admin(engine,'admin',PASSWORD)['id']
    return engine,uid


def login(c):
    r=c.post('/api/auth/login',json={'username':'admin','password':PASSWORD})
    assert r.status_code==200, r.text
    return r


def headers(token): return {'Authorization':'Bearer '+token}


def test_session_lifecycle(ready):
    e,uid=ready
    with TestClient(create_app(e,token='',auth_key=KEY,require_user_auth=True)) as c:
        assert c.get('/api/trends').status_code==401
        assert c.get('/api/health').status_code==200
        r=login(c); t=r.json()['access_token']; old=c.cookies.get(COOKIE)
        assert 'httponly' in r.headers['set-cookie'].lower()
        assert 'samesite=strict' in r.headers['set-cookie'].lower()
        assert c.get('/api/auth/me',headers=headers(t)).json()['role']=='admin'
        assert c.get('/api/trends',headers=headers(t)).status_code==200
        with e.connect() as conn:
            row=conn.execute(select(sessions)).mappings().one()
            assert row['refresh_digest']!=old
        assert c.post('/api/auth/refresh').status_code==403
        r=c.post('/api/auth/refresh',headers={'X-MQI-Session':'1'})
        assert r.status_code==200
        new=c.cookies.get(COOKIE); assert new!=old
        with TestClient(create_app(e,auth_key=KEY)) as replay:
            assert replay.post('/api/auth/refresh',headers={'X-MQI-Session':'1','Cookie':f'{COOKIE}={old}'}).status_code==401
        t=r.json()['access_token']
        assert c.post('/api/auth/logout',headers=headers(t)).status_code==204
        assert c.get('/api/auth/me',headers=headers(t)).status_code==401
        assert c.post('/api/auth/refresh',headers={'X-MQI-Session':'1','Cookie':f'{COOKIE}={new}'}).status_code==401
    assert status(e)['schema_versions']==[1,2,3]


def test_live_role_and_revocation(ready):
    e,uid=ready
    with TestClient(create_app(e,auth_key=KEY,require_user_auth=True)) as c:
        t=login(c).json()['access_token']; h=headers(t)
        assert c.get('/api/auth/audit',headers=h).status_code==200
        with e.begin() as conn: conn.execute(update(users).where(users.c.id==uid).values(role='viewer'))
        assert c.get('/api/auth/audit',headers=h).status_code==403
        assert c.get('/api/executions',headers=h).status_code==200
        with e.begin() as conn: conn.execute(update(users).where(users.c.id==uid).values(active=False))
        assert c.get('/api/executions',headers=h).status_code==401


def test_invalid_expired_and_staging(ready):
    e,uid=ready
    with TestClient(create_app(e,auth_key=KEY)) as c:
        assert c.get('/api/trends').status_code==200
        for name in ['admin','unknown']:
            assert c.post('/api/auth/login',json={'username':name,'password':'incorrect-password'}).status_code==401
        t=login(c).json()['access_token']; claims=jwt.decode(t,KEY,algorithms=['HS256'],audience=AUDIENCE,issuer=ISSUER)
        claims['exp']=utcnow()-timedelta(seconds=1)
        assert c.get('/api/auth/me',headers=headers(jwt.encode(claims,KEY,algorithm='HS256'))).status_code==401
        assert c.get('/api/auth/me',headers=headers(t+'bad')).status_code==401
    with e.connect() as conn:
        assert 'auth.login_failed' in conn.execute(select(audit_events.c.action)).scalars().all()


def test_enforcement_requires_key(tmp_path):
    e=create_engine(f'sqlite:///{tmp_path / "missing.db"}')
    try:
        with pytest.raises(RuntimeError): create_app(e,require_user_auth=True)
    finally: e.dispose()
