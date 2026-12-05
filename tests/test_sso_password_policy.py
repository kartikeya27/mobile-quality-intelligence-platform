"""Security policy regression against isolated SQLite; no live credentials."""
import json
from uuid import uuid4
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import insert, select
from backend.auth import install_auth, sessions, migrate_sessions
from backend.security import users, hash_password, utcnow, migrate, audit_events
from backend.login_limits import migrate_login_limits
from backend.identity_policy import SSO_ONLY
from test_oidc_pilot import pilot, signing, flow, callback, KEY

PW = 'synthetic-password-for-tests'
NEW = 'another-synthetic-password-for-tests'


def login(c, name, password=PW):
    return c.post('/api/auth/login', json={'username':name, 'password':password})


def headers(r):
    assert r.status_code == 200
    return {'Authorization': 'Bearer '+r.json()['access_token']}


def test_linked_password_change_and_reset_forbidden(pilot, monkeypatch):
    c, e, key, jwk = pilot
    assert callback(c, flow(c,monkeypatch,key,jwk)).headers['location']=='/'
    member = c.post('/api/auth/refresh', headers={'X-MQI-Session':'1'})
    h = headers(member)
    uid = member.json()['user']['id']
    assert member.json()['user']['sso_managed'] is True
    assert c.get('/api/auth/me',headers=h).json()['sso_managed'] is True
    for new in (PW, NEW):
        r = c.post('/api/auth/password',headers=h,json={'current_password':PW,'new_password':new})
        assert r.status_code == 403 and r.json()['detail']=='Password is managed by Keycloak'
    admin = login(c,'pilot-admin')
    ah = headers(admin)
    assert admin.json()['user']['sso_managed'] is False
    r = c.post('/api/auth/users/'+uid+'/password',headers=ah,json={'administrator_password':PW,'new_password':NEW})
    assert r.status_code==403 and r.json()['detail']=='Password is managed by Keycloak'
    rows=c.get('/api/auth/users',headers=ah).json()
    assert {x['username']:x['sso_managed'] for x in rows}=={'pilot-admin':False,'pilot-viewer':True}
    assert all('password_hash' not in x for x in rows)
    assert login(c,'pilot-viewer',NEW).status_code==401
    with e.connect() as conn:
        assert conn.execute(select(users.c.password_hash).where(users.c.id==uid)).scalar_one()==SSO_ONLY
    assert c.get('/api/auth/me',headers=h).status_code==200


def test_local_password_change_and_reset_preserved(pilot):
    c,e,_,_=pilot
    ah=headers(login(c,'pilot-admin'))
    created=c.post('/api/auth/users',headers=ah,json={'username':'local-engineer','password':PW,'role':'engineer'})
    assert created.status_code==201 and created.json()['sso_managed'] is False
    uid=created.json()['id']
    mh=headers(login(c,'local-engineer'))
    r=c.post('/api/auth/users/'+uid+'/password',headers=ah,json={'administrator_password':PW,'new_password':NEW})
    assert r.status_code==204
    assert c.get('/api/auth/me',headers=mh).status_code==401
    assert login(c,'local-engineer',NEW).status_code==200
    assert c.post('/api/auth/password',headers=ah,json={'current_password':PW,'new_password':NEW}).status_code==204
    assert c.get('/api/auth/me',headers=ah).status_code==401
    assert login(c,'pilot-admin',NEW).status_code==200


def test_policy_survives_disabled_provider_and_removed_mapping(pilot,monkeypatch):
    _,e,_,_=pilot
    monkeypatch.setenv('MQI_OIDC_ENABLED','0')
    monkeypatch.delenv('MQI_OIDC_LINKS_JSON')
    app=FastAPI();install_auth(app,e,KEY,required=True)
    with TestClient(app) as c:
        assert login(c,'pilot-viewer').status_code==401
        ah=headers(login(c,'pilot-admin'))
        row=next(x for x in c.get('/api/auth/users',headers=ah).json() if x['username']=='pilot-viewer')
        assert row['sso_managed'] is True
        assert c.post('/api/auth/users/'+row['id']+'/password',headers=ah,json={'administrator_password':PW,'new_password':NEW}).status_code==403


def test_first_enrollment_revokes_legacy_sessions_and_is_idempotent(pilot,monkeypatch):
    _,e,_,_=pilot
    monkeypatch.setenv('MQI_OIDC_ENABLED','0')
    monkeypatch.delenv('MQI_OIDC_LINKS_JSON')
    uid=str(uuid4())
    with e.begin() as conn:
        conn.execute(insert(users).values(id=uid,username='legacy-engineer',role='engineer',active=True,password_hash=hash_password(PW),created_at=utcnow()))
    app=FastAPI();install_auth(app,e,KEY,required=True)
    with TestClient(app) as c:
        h=headers(login(c,'legacy-engineer'))
        monkeypatch.setenv('MQI_OIDC_LINKS_JSON',json.dumps({'legacy-sub':uid}))
        app2=FastAPI();install_auth(app2,e,KEY,required=True)
        assert c.get('/api/auth/me',headers=h).status_code==401
        assert c.post('/api/auth/refresh',headers={'X-MQI-Session':'1'}).status_code==401
        assert login(c,'legacy-engineer').status_code==401
        app3=FastAPI();install_auth(app3,e,KEY,required=True)
        with e.connect() as conn:
            assert conn.execute(select(users.c.password_hash).where(users.c.id==uid)).scalar_one()==SSO_ONLY
            events=conn.execute(select(audit_events.c.id).where(audit_events.c.actor_id==uid,audit_events.c.action=='auth.sso_policy_enrolled')).all()
            assert len(events)==1


def test_admin_mapping_fails_closed(pilot,monkeypatch):
    _,e,_,_=pilot
    with e.connect() as conn:
        uid=conn.execute(select(users.c.id).where(users.c.role=='admin')).scalar_one()
        old=conn.execute(select(users.c.password_hash).where(users.c.id==uid)).scalar_one()
    monkeypatch.setenv('MQI_OIDC_LINKS_JSON',json.dumps({'bad-admin-link':uid}))
    with pytest.raises(RuntimeError,match='non-administrator'):
        install_auth(FastAPI(),e,KEY,required=True)
    with e.connect() as conn:
        assert conn.execute(select(users.c.password_hash).where(users.c.id==uid)).scalar_one()==old


def test_malformed_disabled_mapping_fails_closed(pilot,monkeypatch):
    _,e,_,_=pilot
    monkeypatch.setenv('MQI_OIDC_ENABLED','0')
    monkeypatch.setenv('MQI_OIDC_LINKS_JSON','not-json')
    with pytest.raises(ValueError):
        install_auth(FastAPI(),e,KEY,required=True)
