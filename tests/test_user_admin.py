from fastapi.testclient import TestClient
from sqlalchemy import select
from test_auth_sessions import engine, ready, KEY, PASSWORD, headers, login
from backend.main import create_app
from backend.security import audit_events


def test_real_user_management(ready):
    e, uid = ready
    with TestClient(create_app(e, auth_key=KEY, require_user_auth=True)) as admin:
        assert admin.get('/api/auth/users').status_code == 401
        h = headers(login(admin).json()['access_token'])
        assert admin.get('/api/auth/users', headers=h).json()[0]['id'] == uid
        for role in ['engineer', 'viewer']:
            body = {'username':role, 'password':PASSWORD, 'role':role}
            r = admin.post('/api/auth/users', json=body, headers=h)
            assert r.status_code == 201, r.text
            u = r.json()
            assert set(u) == {'id','username','role','active','created_at','sso_managed'}
            assert u['sso_managed'] is False
            assert admin.post('/api/auth/users', json=body, headers=h).status_code == 409
            with TestClient(create_app(e, auth_key=KEY, require_user_auth=True)) as member:
                t = member.post('/api/auth/login',json={'username':role,'password':PASSWORD}).json()['access_token']
                mh = headers(t)
                assert member.get('/api/trends',headers=mh).status_code == 200
                assert member.get('/api/auth/audit',headers=mh).status_code == 403
                assert member.get('/api/auth/users',headers=mh).status_code == 403
                assert member.post('/api/auth/users',json=body,headers=mh).status_code == 403
                assert member.patch('/api/auth/users/'+u['id'],json={'role':'viewer','active':True},headers=mh).status_code == 403
                assert admin.patch('/api/auth/users/'+u['id'],json={'role':'viewer','active':False},headers=h).status_code == 200
                assert member.get('/api/auth/me',headers=mh).status_code == 401
                assert member.post('/api/auth/refresh',headers={'X-MQI-Session':'1'}).status_code == 401
                assert member.post('/api/auth/login',json={'username':role,'password':PASSWORD}).status_code == 401
                assert admin.patch('/api/auth/users/'+u['id'],json={'role':'engineer','active':True},headers=h).status_code == 200
                assert member.post('/api/auth/login',json={'username':role,'password':PASSWORD}).json()['user']['role'] == 'engineer'
        assert admin.patch('/api/auth/users/'+uid,json={'role':'viewer','active':False},headers=h).status_code == 403
        assert admin.post('/api/auth/users',json={'username':'another','password':PASSWORD,'role':'admin'},headers=h).status_code == 422
        assert admin.get('/api/auth/me',headers=h).status_code == 200
        invalid = admin.post('/api/auth/users',json={'username':'another','password':'secret123','role':'viewer'},headers=h)
        assert invalid.status_code == 422 and 'secret123' not in invalid.text
    with e.connect() as conn:
        events = conn.execute(select(audit_events.c.action)).scalars().all()
        assert events.count('users.create') == 2
        assert events.count('users.update') == 4
