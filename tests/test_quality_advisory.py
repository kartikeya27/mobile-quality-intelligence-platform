import pytest
from sqlalchemy import update
from backend.models import Execution
from backend.store import make_engine, metadata, persist
from backend.test_history import CASES, save, assess
from backend.regression import report
from backend.risk_selection import prioritize
from backend.quality_advisory import advisory, signature_groups

@pytest.fixture
def db():
    engine = make_engine('sqlite://')
    metadata.create_all(engine)
    yield engine
    engine.dispose()


def add(db, run, env='api34', outcome='passed', category='none', cases=True):
    row = dict(repository='Android-framework', run_id=str(run), environment=env,
        artifact_id=str(run), total=1, report_files=1, passed=int(outcome=='passed'),
        failed=int(outcome=='failed'), skipped=int(outcome=='skipped'))
    persist(db, Execution.model_validate(row))
    if cases:
        save(db, {'execution':row, 'cases':[{'test_id':'a'*64,'outcome':outcome,'category':category}]})


def release(db):
    reg = report(db)
    return next(r for r in advisory(reg, prioritize(reg), assess(db), [])['releases'] if r['repository']=='Android-framework')


def test_empty(db):
    r=release(db); assert r['level']=='unknown' and r['observed_devices']==0


def test_complete_stable(db):
    for env in ('api34','api35'):
        for run in (1,2): add(db,run,env)
    r=release(db); assert r['level']=='lower_observed_risk' and r['coherent_run_id']=='2'


def test_mixed_runs_unknown(db):
    for run in (1,2): add(db,run)
    for run in (1,3): add(db,run,'api35')
    r=release(db); assert r['level']=='unknown' and 'mixed_workflow_runs' in r['reasons']


def test_failures_visible_despite_missing_matrix(db):
    add(db,1,outcome='failed',category='assertion')
    r=release(db); assert r['level']=='high' and 'missing_expected_devices' in r['reasons']


def test_incomplete_unknown(db):
    for env in ('api34','api35'):
        add(db,1,env); add(db,2,env,cases=False)
    assert release(db)['level']=='unknown'


def test_skips_elevated_with_executed_other_case(db):
    # Use a two-case snapshot so each device has an executed test.
    for env in ('api34','api35'):
        add(db,1,env)
        row=dict(repository='Android-framework',run_id='2',environment=env,artifact_id='2',total=2,report_files=1,passed=1,failed=0,skipped=1)
        persist(db,Execution.model_validate(row)); save(db,{'execution':row,'cases':[{'test_id':'a'*64,'outcome':'passed','category':'none'},{'test_id':'b'*64,'outcome':'skipped','category':'none'}]})
    assert release(db)['level']=='elevated'


def test_all_skipped_unknown(db):
    for env in ('api34','api35'):
        add(db,1,env); add(db,2,env,'skipped')
    assert release(db)['level']=='unknown'


def test_flaky_rate(db):
    add(db,1); add(db,2,outcome='failed',category='assertion'); add(db,3); add(db,4)
    c=assess(db)['candidates'][0]
    assert c['transitions']==2 and c['adjacent_eligible_pairs']==3 and c['transition_rate_percent']==66.7
    assert c['eligible_passes']==3 and c['eligible_failures']==1


def test_artifact_mismatch_breaks_flaky_sequence(db):
    add(db,1); add(db,2,outcome='failed',category='assertion'); add(db,3)
    with db.begin() as c: c.execute(update(CASES).where(CASES.c.run_id=='2').values(artifact_id='9'))
    assert assess(db)['candidates']==[]


def test_gaps_do_not_form_pairs(db):
    add(db,1); add(db,2,outcome='failed',category='assertion'); add(db,3); add(db,4,cases=False); add(db,5,outcome='failed',category='assertion')
    c=assess(db)['candidates'][0]
    assert c['excluded_or_missing']==1 and c['adjacent_eligible_pairs']==2 and c['transition_rate_percent']==100


def evidence(run, env='api34', count=1, repo='Android-framework'):
    return dict(repository=repo,run_id=str(run),environment=env,artifact_id=str(run),failed=count,classifications={'assertion':count})


def test_group_recurrence_not_same_workflow_devices():
    rows=[evidence(1),evidence(1,'api35')]
    g=signature_groups(rows)['groups'][0]; assert g['distinct_devices']==2 and not g['recurring']
    rows.append(evidence(2,count=2)); g=signature_groups(rows)['groups'][0]
    assert g['recurring'] and g['distinct_workflows']==2 and g['failures']==4


def test_groups_separate_repositories_and_invalid():
    rows=[evidence(1),evidence(2,repo='EspressoFramework'),evidence(3)|{'failed':99}]
    g=signature_groups(rows); assert g['invalid_records']==1 and len(g['groups'])==2
    assert not any(x['recurring'] for x in g['groups'])


def test_group_evidence_bounded():
    g=signature_groups([evidence(i) for i in range(1,11)])['groups'][0]
    assert g['distinct_workflows']==10 and len(g['evidence'])==5
