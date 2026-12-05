import json
from pathlib import Path
from zipfile import ZipFile
import pytest
from fastapi.testclient import TestClient
from backend.artifacts import parse_artifact
from backend.main import create_app
from backend.models import Execution
from backend.store import make_engine, metadata, persist, list_executions, Conflict

@pytest.fixture
def entry():
    return Execution(repository='Android-framework', run_id='123', environment='api35', artifact_id='456', passed=9, failed=0, skipped=1, total=10, report_files=1)

@pytest.fixture
def engine(tmp_path):
    e=make_engine('sqlite:///'+str(tmp_path/'test.db')); metadata.create_all(e)
    yield e
    e.dispose()

def test_idempotent_storage(engine, entry):
    assert persist(engine,entry)
    assert not persist(engine,entry)
    assert len(list_executions(engine))==1
    with pytest.raises(Conflict):
        persist(engine,entry.model_copy(update={'passed':8,'failed':1}))

def test_api_auth_and_read(engine,entry):
    with TestClient(create_app(engine, token='local-test')) as client:
        assert client.get('/api/health').json()=={'status':'ok'}
        assert client.post('/api/executions',json=entry.model_dump()).status_code==401
        headers={'Authorization':'Bearer local-test'}
        assert client.post('/api/executions',json=entry.model_dump(),headers=headers).status_code==201
        assert client.post('/api/executions',json=entry.model_dump(),headers=headers).status_code==200
        assert client.get('/api/executions?repository=Android-framework').json()==[entry.model_dump()]
        assert client.get('/api/executions?repository=iOS-framework').json()==[]
        assert client.post('/api/executions',json=entry.model_copy(update={'passed':8,'failed':1}).model_dump(),headers=headers).status_code==409

def test_writes_disabled(engine,entry):
    with TestClient(create_app(engine, token='')) as client:
        assert client.post('/api/executions',json=entry.model_dump()).status_code==503

def test_counts_validation(entry):
    with pytest.raises(ValueError):
        Execution.model_validate({**entry.model_dump(),'total':11})

def test_artifact_dedup(tmp_path):
    xml='<testsuite><testcase name="pass"/><testcase name="skip"><skipped/></testcase><testcase name="fail"><failure>private</failure></testcase></testsuite>'
    z=tmp_path/'artifact.zip'
    with ZipFile(z,'w') as f:
        f.writestr('target/surefire-reports/TEST-TestSuite.xml',xml)
        f.writestr('target/surefire-reports/junitreports/TEST-Demo.xml',xml)
    result=parse_artifact(z,'Android-framework','123','api35','456')
    assert (result.total,result.passed,result.failed,result.skipped,result.report_files)==(3,1,1,1,1)
    assert 'private' not in result.model_dump_json()

def test_separate_reports(tmp_path):
    z=tmp_path/'artifact.zip'
    with ZipFile(z,'w') as f:
        for x in ['A','B']:
            f.writestr(f'reports/TEST-{x}.xml','<testsuite><testcase/></testsuite>')
    assert parse_artifact(z,'EspressoFramework','123','api35','456').total==2

def test_no_report_is_error(tmp_path):
    z=tmp_path/'artifact.zip'
    with ZipFile(z,'w') as f: f.writestr('README','none')
    with pytest.raises(ValueError): parse_artifact(z,'EspressoFramework','123','api35','456')

def test_real_snapshot():
    records=[Execution.model_validate(x) for x in json.loads((Path(__file__).parent.parent/'data/verified-ci-snapshot.json').read_text())]
    assert len(records)==6
    assert sum(x.passed for x in records)==52
    assert sum(x.failed for x in records)==0
    assert sum(x.skipped for x in records)==4
