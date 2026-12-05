import pytest
from sqlalchemy import update
from backend.models import Execution
from backend.store import make_engine, metadata, persist
from backend.test_history import CASES, save
from backend.regression import report

@pytest.fixture
def db():
    engine = make_engine('sqlite://')
    metadata.create_all(engine)
    yield engine
    engine.dispose()


def add(db, run, outcome='passed', category='none', *, evidence=True, tid='a', env='iphone16pro'):
    row = dict(repository='iOS-framework', run_id=str(run), environment=env, artifact_id=str(run),
               total=1, report_files=1, passed=int(outcome=='passed'), failed=int(outcome=='failed'), skipped=int(outcome=='skipped'))
    persist(db, Execution.model_validate(row))
    if evidence:
        save(db, {'execution': row, 'cases': [{'test_id':tid*64,'outcome':outcome,'category':category}]})

@pytest.mark.parametrize('old,new,expected', [
    (('passed','none'),('failed','assertion'),'new_regression_candidates'),
    (('failed','assertion'),('failed','synchronization_or_locator'),'persistent_test_failures'),
    (('failed','assertion'),('passed','none'),'recovered_tests'),
    (('failed','webdriveragent_startup'),('passed','none'),'recovered_infrastructure_signatures'),
    (('passed','none'),('failed','simulator_boot'),'current_infrastructure_failures'),
    (('passed','none'),('failed','unclassified'),'current_unclassified_failures'),
    (('skipped','none'),('failed','assertion'),'failures_without_comparable_baseline'),
])
def test_transitions(db, old, new, expected):
    add(db, 9, *old); add(db, 10, *new)
    r=report(db); assert r['summary'][expected]==1
    assert r['devices'][0]['latest_run_id']=='10'
    if expected!='new_regression_candidates': assert r['summary']['new_regression_candidates']==0


def test_no_baseline(db):
    add(db,1,'failed','assertion')
    assert report(db)['summary']['devices_without_baseline']==1


def test_missing_evidence_no_jump(db):
    add(db,1); add(db,2,evidence=False); add(db,3,'failed','assertion')
    r=report(db); assert r['summary']['incomplete_devices']==1
    assert r['summary']['new_regression_candidates']==0 and r['devices'][0]['baseline_run_id']=='2'


def test_artifact_mismatch(db):
    add(db,1); add(db,2)
    with db.begin() as c: c.execute(update(CASES).where(CASES.c.run_id=='2').values(artifact_id='9'))
    assert report(db)['summary']['incomplete_devices']==1


def test_changed_test_inventory(db):
    add(db,1); add(db,2,'failed','assertion',tid='b')
    r=report(db); assert r['summary']['new_regression_candidates']==0
    assert r['devices'][0]['transitions']=={'failure_without_comparable_baseline':1,'test_not_observed_in_latest_run':1}


def test_empty_and_device_isolation(db):
    assert report(db)['summary']['devices']==0
    add(db,1,env='iphone16'); add(db,2,'failed','assertion')
    r=report(db); assert r['summary']['devices_without_baseline']==2 and r['summary']['compared_devices']==0
