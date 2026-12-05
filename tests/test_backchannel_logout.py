"""Offline signed logout protocol, durable replay and session isolation tests."""
import time
from datetime import timedelta
from uuid import uuid4
import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, insert
from cryptography.hazmat.primitives.asymmetric import rsa
from backend.auth import install_auth, sessions, digest, audit, COOKIE
from backend.security import users, audit_events, utcnow
from backend import backchannel as bc
from test_oidc_pilot import pilot, signing, flow, callback, KEY, ISSUER, CLIENT

URL = '/api/auth/oidc/backchannel-logout'
REFRESH = {'X-MQI-Session':'1'}


def member(c, monkeypatch, key, jwk, sid='fixture-provider-session'):
    assert callback(c, flow(c,monkeypatch,key,jwk,{'sid':sid})).headers['location']=='/'
    r=c.post('/api/auth/refresh',headers=REFRESH)
    assert r.status_code==200
    return {'Authorization':'Bearer '+r.json()['access_token']}, c.cookies.get(COOKIE)


def send(c,key,overrides=None,remove=(),algorithm='RS256'):
    now=int(time.time())
    claims={'iss':ISSUER,'aud':CLIENT,'iat':now,'exp':now+120,'jti':str(uuid4()),
            'events':{bc.EVENT:{}},'sid':'fixture-provider-session','sub':'linked'}
    claims.update(overrides or {})
    for name in remove: claims.pop(name,None)
    token=jwt.encode(claims,key,algorithm=algorithm,headers={'kid':'fixture'})
    return c.post(URL,data={'logout_token':token})


def audit_count(e,action):
    with e.connect() as conn:
        return len(conn.execute(select(audit_events.c.id).where(audit_events.c.action==action)).all())


def test_logout_revokes_access_and_refresh_only_for_matching_sid(pilot,monkeypatch):
    c,e,key,jwk=pilot
    h1,cookie1=member(c,monkeypatch,key,jwk)
    h2,cookie2=member(c,monkeypatch,key,jwk,'another-provider-session')
    h3,cookie3=member(c,monkeypatch,key,jwk)  # two RP sessions of same provider SID
    admin=c.post('/api/auth/login',json={'username':'pilot-admin','password':'synthetic-password-for-tests'})
    ah={'Authorization':'Bearer '+admin.json()['access_token']}
    for h in (h1,h2,h3,ah): assert c.get('/api/auth/me',headers=h).status_code==200
    assert send(c,key).status_code==200
    for h in (h1,h3): assert c.get('/api/auth/me',headers=h).status_code==401
    for cookie in (cookie1,cookie3):
        assert c.post('/api/auth/refresh',headers={**REFRESH,'Cookie':f'{COOKIE}={cookie}'}).status_code==401
    assert c.get('/api/auth/me',headers=h2).status_code==200
    assert c.post('/api/auth/refresh',headers={**REFRESH,'Cookie':f'{COOKIE}={cookie2}'}).status_code==200
    assert c.get('/api/auth/me',headers=ah).status_code==200
    assert audit_count(e,'auth.oidc_backchannel_logout')==2


@pytest.mark.parametrize('changes,remove',[
    ({'iss':'https://other.invalid'},()),({'aud':'other'},()),({'nonce':'x'},()),
    ({'events':{}},()),({'events':{bc.EVENT:True}},()),({'sid':''},()),
    ({'jti':''},()),({'sub':'different-subject'},()),({'sub':None},()),
    ({'iat':1},()),({'exp':1},()),({'iat':str(int(time.time()))},()),
    ({},('sid',)),({},('jti',)),({},('exp',)),({},('events',)),
])
def test_invalid_logout_preserves_session(pilot,monkeypatch,changes,remove):
    c,e,key,jwk=pilot
    h,_=member(c,monkeypatch,key,jwk)
    assert send(c,key,changes,remove).status_code==400
    assert c.get('/api/auth/me',headers=h).status_code==200
    assert audit_count(e,'auth.oidc_backchannel_logout')==0


def test_signature_algorithm_and_request_validation(pilot,monkeypatch):
    c,e,key,jwk=pilot
    h,_=member(c,monkeypatch,key,jwk)
    other=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    assert send(c,other).status_code==400
    assert send(c,'synthetic-hmac-key-not-for-production',algorithm='HS256').status_code==400
    assert c.post(URL,json={'logout_token':'bogus'}).status_code==400
    assert c.post(URL,content='logout_token=x&logout_token=y',headers={'Content-Type':'application/x-www-form-urlencoded'}).status_code==400
    assert c.post(URL,content='logout_token='+'x'*65536,headers={'Content-Type':'application/x-www-form-urlencoded'}).status_code==400
    assert c.get('/api/auth/me',headers=h).status_code==200


def test_replay_idempotent_after_restart_and_conflicting_jti_denied(pilot,monkeypatch):
    c,e,key,jwk=pilot
    h,_=member(c,monkeypatch,key,jwk)
    now=int(time.time()); claims={'jti':'stable-jti','iat':now,'exp':now+120}
    assert send(c,key,claims).status_code==200
    app=FastAPI();install_auth(app,e,KEY,required=True)
    with TestClient(app) as restarted:
        assert send(restarted,key,claims).status_code==200
        assert send(restarted,key,{**claims,'sid':'different'}).status_code==400
        assert restarted.get('/api/auth/me',headers=h).status_code==401
    assert audit_count(e,'auth.oidc_backchannel_logout')==1
    with e.connect() as conn: assert len(conn.execute(select(bc.receipts)).all())==1


def test_logout_before_callback_tombstone_blocks_new_session(pilot,monkeypatch):
    c,e,key,jwk=pilot
    state=flow(c,monkeypatch,key,jwk)
    assert send(c,key,remove=('sub',)).status_code==200
    assert callback(c,state).headers['location']=='/?sso=failed'
    with e.connect() as conn: assert not conn.execute(select(sessions)).all()
    h,_=member(c,monkeypatch,key,jwk,'fresh-provider-session')
    assert c.get('/api/auth/me',headers=h).status_code==200


def test_upgrade_revokes_unmapped_mfa_sessions_not_admin(pilot,monkeypatch):
    c,e,key,jwk=pilot
    h,_=member(c,monkeypatch,key,jwk)
    admin=c.post('/api/auth/login',json={'username':'pilot-admin','password':'synthetic-password-for-tests'})
    ah={'Authorization':'Bearer '+admin.json()['access_token']}
    old=str(uuid4());now=utcnow()
    with e.begin() as conn:
        uid=conn.execute(select(users.c.id).where(users.c.username=='pilot-viewer')).scalar_one()
        conn.execute(insert(sessions).values(id=old,user_id=uid,refresh_digest=digest('legacy-mfa'),created_at=now,expires_at=now+timedelta(minutes=5)))
        audit(conn,uid,'auth.oidc_mfa',old)
    app=FastAPI();install_auth(app,e,KEY,required=True)
    with TestClient(app) as restarted:
        assert restarted.get('/api/auth/me',headers=h).status_code==200
        assert restarted.get('/api/auth/me',headers=ah).status_code==200
        assert restarted.post('/api/auth/refresh',headers={**REFRESH,'Cookie':f'{COOKIE}=legacy-mfa'}).status_code==401
    assert audit_count(e,'auth.oidc_unmapped_revoked')==1


def test_id_token_without_sid_or_with_logout_event_is_rejected(pilot,monkeypatch):
    c,e,key,jwk=pilot
    for claims in ({'sid':None},{'events':{bc.EVENT:{}}}):
        assert callback(c,flow(c,monkeypatch,key,jwk,claims)).headers['location']=='/?sso=failed'
    with e.connect() as conn: assert not conn.execute(select(sessions)).all()
