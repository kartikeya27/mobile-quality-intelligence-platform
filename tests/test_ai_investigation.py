import json
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from backend.main import create_app
from backend.store import metadata, persist
from backend.models import Execution
from backend.security import migrate, bootstrap_admin, users, audit_events
from backend.auth import migrate_sessions
from backend.login_limits import migrate_login_limits
from backend.evidence_store import migrate as migrate_evidence, persist_report
from backend import ai_investigation as ai

KEY='synthetic-test-signing-key-never-for-production-123'
PASSWORD='synthetic-test-password-never-for-production'
TARGET={'repository':'iOS-framework','environment':'iphone16pro','run_id':'123','artifact_id':'456'}
CATS={'simulator_boot':1,'webdriveragent_startup':2}

@pytest.fixture
def setup(tmp_path):
    engine=create_engine(f'sqlite:///{tmp_path / "ai.db"}')
    metadata.create_all(engine); migrate(engine); migrate_sessions(engine); migrate_login_limits(engine); migrate_evidence(engine)
    uid=bootstrap_admin(engine,'admin',PASSWORD)['id']
    persist(engine,Execution(**TARGET,passed=6,failed=3,skipped=1,total=10,report_files=1))
    persist_report(engine,{'source':'classified_junit_evidence','errors':[],'evidence':[{**TARGET,'counts':{'passed':6,'failed':3,'skipped':1},'classifications':CATS}]})
    try:
        with TestClient(create_app(engine,auth_key=KEY,require_user_auth=True)) as client:
            token=client.post('/api/auth/login',json={'username':'admin','password':PASSWORD}).json()['access_token']
            yield engine,uid,client,{'Authorization':'Bearer '+token}
    finally: engine.dispose()


def test_model_order_and_audit(setup,monkeypatch):
    e,uid,c,h=setup
    model=Mock(return_value=['simulator_boot','webdriveragent_startup']); monkeypatch.setattr(ai,'model_order',model)
    r=c.post('/api/intelligence/investigate',json=TARGET,headers=h)
    assert r.status_code==200,r.text
    assert r.headers['cache-control']=='no-store'
    data=r.json(); assert data['model_status']=='accepted_unverified_advice' and data['evidence']==TARGET
    assert [x['category'] for x in data['checks']]==['simulator_boot','webdriveragent_startup']
    model.assert_called_once_with(CATS)
    with e.connect() as conn:
        rows=conn.execute(select(audit_events.c.action).where(audit_events.c.target_id=='456')).scalars().all()
    assert set(rows)=={'ai.investigation_requested','ai.investigation_completed'}
    assert c.post('/api/intelligence/investigate',json=TARGET,headers=h).status_code==429


def test_roles_and_invalid_identity(setup,monkeypatch):
    e,uid,c,h=setup
    model=Mock(return_value=list(CATS)); monkeypatch.setattr(ai,'model_order',model)
    assert c.post('/api/intelligence/investigate',json=TARGET).status_code==401
    with e.begin() as conn: conn.execute(update(users).where(users.c.id==uid).values(role='viewer'))
    assert c.post('/api/intelligence/investigate',json=TARGET,headers=h).status_code==403
    with e.begin() as conn: conn.execute(update(users).where(users.c.id==uid).values(role='engineer'))
    assert c.post('/api/intelligence/investigate',json={**TARGET,'artifact_id':'999'},headers=h).status_code==404
    assert c.post('/api/intelligence/investigate',json={**TARGET,'prompt':'untrusted'},headers=h).status_code==422
    model.assert_not_called()
    assert c.post('/api/intelligence/investigate',json=TARGET,headers=h).status_code==200


@pytest.mark.parametrize('bad',[['unclassified','simulator_boot'],['simulator_boot','simulator_boot'],TimeoutError()])
def test_fallback(setup,monkeypatch,bad):
    e,uid,c,h=setup
    model=Mock(side_effect=bad) if isinstance(bad,Exception) else Mock(return_value=bad)
    monkeypatch.setattr(ai,'model_order',model)
    r=c.post('/api/intelligence/investigate',json=TARGET,headers=h)
    assert r.status_code==200,r.text
    assert r.json()['model_status']=='deterministic_fallback'
    assert [v['category'] for v in r.json()['checks']]==['webdriveragent_startup','simulator_boot']


def test_transport_schema(monkeypatch):
    connection=Mock(); response=connection.getresponse.return_value; response.status=200
    response.read.return_value=json.dumps({'done':True,'response':json.dumps({'order':list(CATS)})}).encode()
    factory=Mock(return_value=connection);monkeypatch.setattr(ai.http.client,'HTTPConnection',factory)
    assert ai.model_order(CATS)==list(CATS)
    factory.assert_called_once_with('host.docker.internal',11434,timeout=45)
    payload=json.loads(connection.request.call_args.kwargs['body']); assert payload['model']=='qwen2.5:3b'
    assert payload['format']['properties']['order']['items']['enum']==sorted(CATS)
    assert 'artifact_id' not in payload['prompt'] and 'repository' not in payload['prompt']
    connection.close.assert_called_once()
