from fastapi.testclient import TestClient
from sqlalchemy import select
from test_auth_sessions import engine, ready, KEY, PASSWORD, headers, login
from backend.main import create_app
from backend.security import audit_events, users, verify_password

NEW = 'new-test-password-only-not-for-deployment'
RESET = 'reset-test-password-only-not-for-deployment'


def test_change_password_revokes_all_sessions(ready):
    e, uid = ready
    with TestClient(create_app(e, auth_key=KEY, require_user_auth=True)) as c, TestClient(create_app(e, auth_key=KEY)) as other:
        h = headers(login(c).json()['access_token'])
        h2 = headers(login(other).json()['access_token'])
        assert c.post('/api/auth/password', json={'current_password': PASSWORD, 'new_password': NEW}).status_code == 401
        assert c.post('/api/auth/password', headers=h, json={'current_password':'incorrect-password','new_password':NEW}).status_code == 403
        bad = c.post('/api/auth/password', headers=h, json={'current_password':PASSWORD,'new_password':'bad-secret'})
        assert bad.status_code == 422 and 'bad-secret' not in bad.text and PASSWORD not in bad.text
        assert c.post('/api/auth/password', headers=h, json={'current_password':PASSWORD,'new_password':PASSWORD}).status_code == 422
        assert c.post('/api/auth/password', headers=h, json={'current_password':PASSWORD,'new_password':NEW}).status_code == 204
        for client, token in [(c,h),(other,h2)]:
            assert client.get('/api/auth/me', headers=token).status_code == 401
            assert client.post('/api/auth/refresh',headers={'X-MQI-Session':'1'}).status_code == 401
        assert c.post('/api/auth/login',json={'username':'admin','password':PASSWORD}).status_code == 401
        assert c.post('/api/auth/login',json={'username':'admin','password':NEW}).status_code == 200
    with e.connect() as conn:
        encoded = conn.execute(select(users.c.password_hash).where(users.c.id==uid)).scalar_one()
        assert encoded != NEW and verify_password(encoded, NEW)
        actions = conn.execute(select(audit_events.c.action)).scalars().all()
        assert 'auth.password_changed' in actions and 'auth.password_change_failed' in actions


def test_admin_reset_requires_reauthentication_and_revokes(ready):
    e, uid = ready
    with TestClient(create_app(e, auth_key=KEY, require_user_auth=True)) as admin, TestClient(create_app(e, auth_key=KEY)) as member:
        h = headers(login(admin).json()['access_token'])
        r = admin.post('/api/auth/users', headers=h, json={'username':'viewer','password':PASSWORD,'role':'viewer'})
        target = r.json()['id']
        mh = headers(member.post('/api/auth/login',json={'username':'viewer','password':PASSWORD}).json()['access_token'])
        path = '/api/auth/users/'+target+'/password'
        body = {'administrator_password': PASSWORD,'new_password':RESET}
        assert member.post(path,headers=mh,json=body).status_code == 403
        assert admin.post('/api/auth/users/'+uid+'/password',headers=h,json=body).status_code == 403
        assert admin.post(path,headers=h,json={**body,'administrator_password':'incorrect-password'}).status_code == 403
        assert member.get('/api/auth/me',headers=mh).status_code == 200
        assert admin.post(path,headers=h,json=body).status_code == 204
        assert member.get('/api/auth/me',headers=mh).status_code == 401
        assert member.post('/api/auth/refresh',headers={'X-MQI-Session':'1'}).status_code == 401
        assert member.post('/api/auth/login',json={'username':'viewer','password':PASSWORD}).status_code == 401
        assert member.post('/api/auth/login',json={'username':'viewer','password':RESET}).json()['user']['role'] == 'viewer'
        assert admin.get('/api/auth/me',headers=h).status_code == 200
    with e.connect() as conn:
        actions = conn.execute(select(audit_events.c.action)).scalars().all()
        assert 'users.password_reset' in actions and 'users.password_reset_failed' in actions
