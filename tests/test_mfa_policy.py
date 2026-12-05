"""Synthetic signed tokens and isolated database; never uses live credentials."""
from datetime import timedelta
from uuid import uuid4
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, insert, update
from backend.auth import install_auth, sessions, digest, audit
from backend.security import users, audit_events, utcnow
from test_oidc_pilot import pilot, signing, flow, callback, KEY

@pytest.mark.parametrize('amr', [None, [], ['pwd'], ['otp'], ['mfa'], 'pwd otp', ['pwd', 1, 'otp'], {'pwd':True,'otp':True}])
def test_missing_or_malformed_mfa_claim_rejected(pilot, monkeypatch, amr):
    c,e,key,jwk=pilot
    state=flow(c,monkeypatch,key,jwk,{'amr':amr})
    assert callback(c,state).headers['location']=='/?sso=failed'
    assert not c.cookies.get('mqi_stage_refresh')
    with e.connect() as conn:
        assert not conn.execute(select(sessions)).all()

def test_verified_factors_audited(pilot,monkeypatch):
    c,e,key,jwk=pilot
    assert callback(c,flow(c,monkeypatch,key,jwk)).headers['location']=='/'
    with e.connect() as conn:
        sid=conn.execute(select(sessions.c.id)).scalar_one()
        assert conn.execute(select(audit_events.c.id).where(audit_events.c.target_id==sid,audit_events.c.action=='auth.oidc_mfa')).scalar_one()

def test_restart_revokes_pre_mfa_only(pilot,monkeypatch):
    c,e,key,jwk=pilot
    assert callback(c,flow(c,monkeypatch,key,jwk)).headers['location']=='/'
    member=c.post('/api/auth/refresh',headers={'X-MQI-Session':'1'}).json()
    admin=c.post('/api/auth/login',json={'username':'pilot-admin','password':'synthetic-password-for-tests'}).json()
    mh={'Authorization':'Bearer '+member['access_token']}; ah={'Authorization':'Bearer '+admin['access_token']}
    old=str(uuid4()); now=utcnow()
    with e.begin() as conn:
        uid=member['user']['id']
        conn.execute(insert(sessions).values(id=old,user_id=uid,refresh_digest=digest('synthetic-old-refresh'),created_at=now,expires_at=now+timedelta(minutes=10)))
        audit(conn,uid,'auth.oidc_login',old)
    app=FastAPI();install_auth(app,e,KEY,required=True)
    with TestClient(app) as restarted:
        assert restarted.get('/api/auth/me',headers=mh).status_code==200
        assert restarted.get('/api/auth/me',headers=ah).status_code==200
    with e.connect() as conn:
        assert conn.execute(select(sessions.c.revoked_at).where(sessions.c.id==old)).scalar_one() is not None
