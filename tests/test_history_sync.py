import json
import os
import subprocess
from pathlib import Path
from zipfile import ZipFile
import pytest
from fastapi.testclient import TestClient
from backend.models import Execution
from backend.store import make_engine, metadata, persist
from backend.main import create_app
from backend.trends import trends, latest_complete
from scripts.sync_github import collect

ROOT = Path(__file__).resolve().parents[1]

def row(run, env, passed=1, failed=0, repo='Android-framework', artifact='1'):
    return Execution(repository=repo, run_id=str(run), environment=env, artifact_id=artifact,
                     passed=passed, failed=failed, skipped=0, total=passed+failed, report_files=1)

@pytest.fixture
def engine(tmp_path):
    e=make_engine('sqlite:///'+str(tmp_path/'history.db')); metadata.create_all(e)
    yield e; e.dispose()

def test_historical_order_and_partial_exclusion(engine):
    for record in [row(9,'api34'), row(9,'api35'), row(10,'api34',0,1)]:
        persist(engine,record)
    points=trends(engine)
    assert [p['run_id'] for p in points]==['9','10']
    assert points[0]['complete'] and points[0]['pass_rate']==100
    assert not points[1]['complete'] and points[1]['missing_environments']==['api35']
    assert latest_complete(points)[0]['run_id']=='9'
    assert trends(engine,limit=1)[0]['run_id']=='10'

def test_trends_api_actual_history(engine):
    history=json.loads((ROOT/'data/verified-ci-history.json').read_text())
    for x in history: persist(engine,Execution.model_validate(x))
    with TestClient(create_app(engine,token='')) as client:
        result=client.get('/api/trends').json()
        assert len(result['runs']) >= 5
        assert sum(r['passed'] for r in result['latest_complete'])==52
        assert sum(r['failed'] for r in result['latest_complete'])==0
        assert all(r['complete'] for r in result['latest_complete'])
        assert len(client.get('/api/trends?repository=Android-framework&limit=1').json()['runs'])==1
        assert client.get('/api/trends?limit=0').status_code==422

def test_sync_only_matching_artifacts():
    def fake_json(args):
        if args[0]=='run': return [{'databaseId':123,'conclusion':'success','event':'pull_request'},{'databaseId':124,'conclusion':'cancelled','event':'pull_request'}]
        return [{'artifacts':[{'id':1,'name':'android-device-evidence-api-34','expired':False,'size_in_bytes':1000},{'id':2,'name':'android-device-evidence-api-35','expired':False,'size_in_bytes':1000},{'id':3,'name':'raw-logs','expired':False,'size_in_bytes':1000}]}]
    downloaded=[]
    def fake_download(repo,aid,dest):
        downloaded.append(aid)
        with ZipFile(dest,'w') as z: z.writestr('TEST-TestSuite.xml','<testsuite><testcase name="demo"/></testsuite>')
    records,errors=collect(5,['Android-framework'],fake_json,fake_download)
    assert not errors and downloaded==['1','2']
    assert {x['environment'] for x in records}=={'api34','api35'}

def test_sync_missing_expired_and_ambiguous_artifacts():
    def fake_json(args):
        if args[0]=='run': return [{'databaseId':123,'conclusion':'failure','event':'workflow_dispatch'}]
        return [{'artifacts':[{'id':1,'name':'android-device-evidence-api-34','expired':True},{'id':2,'name':'android-device-evidence-api-35','expired':False},{'id':3,'name':'android-device-evidence-api-35','expired':False}]}]
    def no_download(*args): pytest.fail('Should not download missing or ambiguous artifacts')
    records,errors=collect(5,['Android-framework'],fake_json,no_download)
    assert not records and len(errors)==2

def test_sync_list_failure_is_explicit():
    def fail(args): raise subprocess.CalledProcessError(1,args)
    records,errors=collect(5,['Android-framework'],fail)
    assert not records and errors==[{'repository':'Android-framework','error':'CalledProcessError'}]

def test_sync_artifact_parse_failure_does_not_publish_fake_pass():
    def fake_json(args):
        if args[0]=='run': return [{'databaseId':123,'conclusion':'failure','event':'pull_request'}]
        return [{'artifacts':[{'id':1,'name':'android-device-evidence-api-34','expired':False,'size_in_bytes':100}]}]
    def fake_download(repo,aid,dest): dest.write_bytes(b'not zip')
    records,errors=collect(5,['Android-framework'],fake_json,fake_download)
    assert not records and len(errors)==2 and errors[0]['error']=='BadZipFile'

@pytest.mark.skipif(not os.getenv('TEST_DATABASE_URL'),reason='Dedicated PostgreSQL integration database not configured')
def test_postgres_integration():
    import uuid
    from sqlalchemy import delete
    from backend.store import executions
    e=make_engine(os.environ['TEST_DATABASE_URL']); metadata.create_all(e)
    run=str(uuid.uuid4().int % 10**19)
    try:
        with TestClient(create_app(e, token='integration-test-token')) as client:
            for env in ('api34','api35'):
                payload=row(run,env).model_dump()
                assert client.post('/api/executions',json=payload,headers={'Authorization':'Bearer integration-test-token'}).status_code==201
                assert client.post('/api/executions',json=payload,headers={'Authorization':'Bearer integration-test-token'}).status_code==200
            points=client.get('/api/trends?repository=Android-framework&limit=100').json()['runs']
            point=next(p for p in points if p['run_id']==run)
            assert point['complete'] and point['passed']==2
    finally:
        with e.begin() as conn: conn.execute(delete(executions).where(executions.c.run_id==run,executions.c.repository=='Android-framework'))
        e.dispose()

def test_central_analysis_uses_counts_only():
    from scripts.analyze_history import analyze
    records=[row(9,'api34',0,1).model_dump(),row(9,'api35').model_dump()]
    def model(name,evidence):
        assert evidence==[{'repository':'Android-framework','passed':1,'failed':1,'skipped':0}]
        return {'suggestions':[{'repository':'Android-framework','next_check':'Reproduce the device failure and inspect classified exceptions.'}]}
    result=analyze(records,'local',model)
    assert result['source']=='deterministic_with_local_model'

def test_central_analysis_fallback_and_no_failures():
    from scripts.analyze_history import analyze
    def unavailable(*args): raise OSError('unavailable')
    records=[row(9,'api34',0,1).model_dump(),row(9,'api35').model_dump()]
    result=analyze(records,'local',unavailable)
    assert result['source']=='deterministic' and result['model_status']=='unavailable_or_invalid'
    clean=[row(9,'api34').model_dump(),row(9,'api35').model_dump()]
    assert analyze(clean,'local',lambda *_: pytest.fail('Model should not run'))['model_status']=='not_needed_no_failures_in_complete_matrices'

def test_central_analysis_rejects_wrong_repository():
    from scripts.analyze_history import analyze
    records=[row(9,'api34',0,1).model_dump(),row(9,'api35').model_dump()]
    result=analyze(records,'local',lambda *_:{'suggestions':[{'repository':'iOS-framework','next_check':'Unrelated'}]})
    assert result['source']=='deterministic' and 'model_suggestions' not in result
