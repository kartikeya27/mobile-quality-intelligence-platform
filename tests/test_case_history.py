from pathlib import Path
from zipfile import ZipFile
import pytest
from backend.models import Execution
from backend.store import make_engine,metadata,persist
from backend.test_history import migrate,pending,save,assess
from scripts.sync_case_history import parse,sync

@pytest.fixture
def db():
    e=make_engine('sqlite://'); metadata.create_all(e); migrate(e)
    yield e; e.dispose()

def sample(run, outcome='passed', category='none'):
    r=dict(repository='iOS-framework',run_id=str(run),environment='iphone16pro',artifact_id=str(run),passed=int(outcome=='passed'),failed=int(outcome=='failed'),skipped=int(outcome=='skipped'),total=1,report_files=1)
    return {'execution':r,'cases':[dict(test_id='a'*64,outcome=outcome,category=category)]}

def put(db,report):
    persist(db,Execution.model_validate(report['execution'])); return save(db,report)

def test_idempotent(db):
    r=sample(1); assert put(db,r)['inserted']==1
    assert save(db,r)['inserted']==0 and pending(db,10)['pending']==0

def test_count_mismatch(db):
    r=sample(1); persist(db,Execution.model_validate(r['execution'])); r['cases'][0]['outcome']='skipped'
    with pytest.raises(ValueError): save(db,r)
    assert pending(db,10)['pending']==1

def test_candidate(db):
    for r in [sample(1),sample(2,'failed','assertion'),sample(3)]: put(db,r)
    assert assess(db)['candidates'][0]['transitions']==2

@pytest.mark.parametrize('outcome,category',[('failed','simulator_boot'),('failed','unclassified'),('skipped','none')])
def test_exclusions(db,outcome,category):
    for r in [sample(1),sample(2,outcome,category),sample(3)]: put(db,r)
    assert not assess(db)['candidates']

def test_missing_breaks_transition(db):
    put(db,sample(1)); persist(db,Execution.model_validate(sample(2)['execution'])); put(db,sample(3,'failed','assertion')); put(db,sample(4))
    assert not assess(db)['candidates']

def test_parse(tmp_path):
    p=tmp_path/'x.zip'; xml='<testsuite><testcase classname="SecretClass" name="secretMethod"><failure type="AssertionError">TOKEN</failure></testcase></testsuite>'
    with ZipFile(p,'w') as z:
        z.writestr('target/TEST-TestSuite.xml',xml); z.writestr('target/junitreports/TEST-a.xml',xml)
    cases,n=parse(p); assert n==1 and cases[0]['category']=='assertion' and 'secret' not in str(cases).lower() and 'TOKEN' not in str(cases)

def test_duplicate_rejected(tmp_path):
    p=tmp_path/'x.zip'
    with ZipFile(p,'w') as z: z.writestr('TEST-a.xml','<testsuite><testcase classname="A" name="b"/><testcase classname="A" name="b"/></testsuite>')
    with pytest.raises(ValueError): parse(p)

def test_partial_batch():
    rows=[sample(1)['execution'],sample(2)['execution']]
    def collect(r):
        if r['run_id']=='1': raise ValueError('secret')
        return sample(2)
    result=sync({'pending':2,'records':rows},collect,lambda r:{'inserted':1})
    assert result['inserted_cases']==1 and len(result['errors'])==1 and 'secret' not in str(result)
