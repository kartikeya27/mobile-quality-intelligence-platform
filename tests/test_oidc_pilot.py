"""Offline OIDC protocol and existing MQI session regression tests."""
import time
from urllib.parse import urlparse, parse_qs
from uuid import uuid4
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, select, update
from backend import oidc
from backend.auth import install_auth, migrate_sessions, sessions
from backend.security import migrate, users, hash_password, utcnow
from backend.login_limits import migrate_login_limits

KEY = 'synthetic-test-key-not-for-deployment-0123456789'
ISSUER = 'http://127.0.0.1:8180/realms/mqi'
CLIENT = 'mqi-pilot'

@pytest.fixture(scope='module')
def signing():
    key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(),as_dict=True)
    jwk.update(kid='fixture',alg='RS256',use='sig')
    return key,jwk

@pytest.fixture
def pilot(tmp_path,monkeypatch,signing):
    import json
    engine = create_engine(f'sqlite:///{tmp_path / "pilot.db"}')
    migrate(engine);migrate_sessions(engine);migrate_login_limits(engine)
    uid=str(uuid4());admin=str(uuid4())
    with engine.begin() as c:
        for ident,name,role in ((uid,'pilot-viewer','viewer'),(admin,'pilot-admin','admin')):
            c.execute(insert(users).values(id=ident,username=name,role=role,active=True,password_hash=hash_password('synthetic-password-for-tests'),created_at=utcnow()))
    for k,v in {'MQI_OIDC_ENABLED':'1','MQI_OIDC_LOCAL_PILOT':'1','MQI_OIDC_ISSUER':ISSUER,'MQI_OIDC_BACKCHANNEL':ISSUER,'MQI_OIDC_CLIENT_ID':CLIENT,'MQI_OIDC_CLIENT_SECRET':'test-secret-not-for-deployment-0123456789','MQI_OIDC_CALLBACK':'http://127.0.0.1:8080/api/auth/oidc/callback','MQI_OIDC_LINKS_JSON':json.dumps({'linked':uid})}.items():
        monkeypatch.setenv(k,v)
    key,jwk=signing
    app=FastAPI();install_auth(app,engine,KEY,required=True)
    with TestClient(app,base_url='http://127.0.0.1:8080',follow_redirects=False) as client:
        yield client,engine,key,jwk
    engine.dispose()

def flow(client,monkeypatch,key,jwk,overrides=None,bad_signature=False):
    start=client.get('/api/auth/oidc/start');assert start.status_code==303
    q=parse_qs(urlparse(start.headers['location']).query)
    assert q['code_challenge_method']==['S256']
    assert q['prompt']==['login']
    assert 'httponly' in start.headers['set-cookie'].lower()
    now=int(time.time());claims={'iss':ISSUER,'aud':CLIENT,'sub':'linked','iat':now,'exp':now+180,'nonce':q['nonce'][0], 'amr':['pwd','otp'], 'sid':'fixture-provider-session'}
    claims.update(overrides or {})
    signer=rsa.generate_private_key(public_exponent=65537,key_size=2048) if bad_signature else key
    token=jwt.encode(claims,signer,algorithm='RS256',headers={'kid':'fixture'})
    def provider(url,data=None,headers=None):
        if url.endswith('/certs'): return {'keys':[jwk]}
        assert url.endswith('/token')
        import hashlib,base64
        sent=parse_qs(data.decode()); verifier=sent['code_verifier'][0]
        assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()==q['code_challenge'][0]
        return {'id_token':token}
    monkeypatch.setattr(oidc,'get_json',provider)
    return q['state'][0]

def callback(client,state):
    return client.get('/api/auth/oidc/callback',params={'state':state,'code':'synthetic-code'})

def test_linked_identity_uses_revocable_local_session(pilot,monkeypatch):
    client,engine,key,jwk=pilot
    assert client.get('/api/auth/oidc/config').json()=={'enabled':True,'mfa_required':True}
    r=callback(client,flow(client,monkeypatch,key,jwk));assert r.headers['location']=='/'
    assert client.cookies.get('mqi_stage_refresh')
    r=client.post('/api/auth/refresh',headers={'X-MQI-Session':'1'});assert r.status_code==200,r.text
    assert r.json()['user']['role']=='viewer'
    assert r.json()['user']['sso_managed'] is True
    h={'Authorization':'Bearer '+r.json()['access_token']}
    assert client.get('/api/auth/me',headers=h).status_code==200
    assert client.get('/api/auth/audit',headers=h).status_code==403
    logout=client.post('/api/auth/logout',headers=h)
    assert logout.status_code==204
    target=urlparse(logout.headers['X-MQI-Logout-URL'])
    assert target.scheme+'://'+target.netloc+target.path==ISSUER+'/protocol/openid-connect/logout'
    assert parse_qs(target.query)=={'client_id':[CLIENT], 'post_logout_redirect_uri':['http://127.0.0.1:8080/']}
    from backend.auth import COOKIE
    assert not client.cookies.get(COOKIE)
    assert client.get('/api/auth/me',headers=h).status_code==401
    with engine.connect() as c:
        row=c.execute(select(sessions)).mappings().one();assert row['revoked_at'] is not None

@pytest.mark.parametrize('claims,bad_sig',[({'iss':'https://wrong.invalid'},False),({'aud':'wrong'},False),({'nonce':'wrong'},False),({'exp':1},False),({'sub':'unknown'},False),({'sub':'admin-sub'},False),({'azp':'wrong'},False),({},True)])
def test_invalid_identity_rejected(pilot,monkeypatch,claims,bad_sig):
    client,engine,key,jwk=pilot
    r=callback(client,flow(client,monkeypatch,key,jwk,claims,bad_sig));assert r.headers['location']=='/?sso=failed'
    assert not client.cookies.get('mqi_stage_refresh')
    with engine.connect() as c: assert not c.execute(select(sessions)).all()

def test_state_mismatch(pilot,monkeypatch):
    client,engine,key,jwk=pilot;flow(client,monkeypatch,key,jwk)
    r=callback(client,'wrong');assert r.headers['location']=='/?sso=failed'
    assert not client.cookies.get('mqi_stage_refresh')

def test_disabled_mode_preserves_local_admin_only(pilot,monkeypatch):
    _,engine,_,_=pilot;monkeypatch.setenv('MQI_OIDC_ENABLED','0')
    app=FastAPI();install_auth(app,engine,KEY,required=True)
    with TestClient(app) as c:
        assert c.get('/api/auth/oidc/config').json()=={'enabled':False,'mfa_required':False}
        assert c.get('/api/auth/oidc/start').status_code==404
        r=c.post('/api/auth/login',json={'username':'pilot-viewer','password':'synthetic-password-for-tests'});assert r.status_code==401
        r=c.post('/api/auth/login',json={'username':'pilot-admin','password':'synthetic-password-for-tests'});assert r.status_code==200

def test_local_admin_logout_does_not_end_sso(pilot):
    client,engine,key,jwk=pilot
    denied=client.post('/api/auth/login',json={'username':'pilot-viewer','password':'synthetic-password-for-tests'})
    assert denied.status_code==401
    login=client.post('/api/auth/login',json={'username':'pilot-admin','password':'synthetic-password-for-tests'})
    assert login.status_code==200
    h={'Authorization':'Bearer '+login.json()['access_token']}
    r=client.post('/api/auth/logout',headers=h)
    assert r.status_code==204
    assert 'X-MQI-Logout-URL' not in r.headers
    assert client.get('/api/auth/me',headers=h).status_code==401


def test_disabled_linked_account(pilot,monkeypatch):
    client,engine,key,jwk=pilot
    with engine.begin() as c:c.execute(update(users).where(users.c.role=='viewer').values(active=False))
    r=callback(client,flow(client,monkeypatch,key,jwk));assert r.headers['location']=='/?sso=failed'
    assert not client.cookies.get('mqi_stage_refresh')
