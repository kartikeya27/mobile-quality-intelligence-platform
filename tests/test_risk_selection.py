import pytest
from backend.risk_selection import prioritize, report
from backend.store import make_engine, metadata, persist
from backend.models import Execution
from backend.test_history import save


def device(status='compared', failed=0, skipped=0, findings=()):
    return dict(repository='iOS-framework', environment='iphone16pro', latest_run_id='2',
                baseline_run_id='1', status=status,
                latest_counts={'passed': 2, 'failed': failed, 'skipped': skipped},
                findings=[{'status': x, 'test_id': str(i)*64} for i,x in enumerate(findings)])


def target(d):
    plan=prioritize({'devices':[d], 'limitations':'source limitation'})
    assert plan['summary']['tests_excluded']==0
    assert all(x['execution_policy']=='retain_full_suite' for x in plan['devices'])
    return next(x for x in plan['devices'] if x['environment']=='iphone16pro')


@pytest.mark.parametrize('label', ['new_regression_candidate','persistent_test_failure',
    'current_infrastructure_failure','persistent_infrastructure_failure',
    'current_unclassified_failure','failure_without_comparable_baseline'])
def test_current_failures(label):
    d=target(device(failed=1,findings=[label])); assert d['priority']=='P0'
    assert d['test_targets'][0]['reason']==label


@pytest.mark.parametrize('label', ['recovered_test','recovered_infrastructure_signature',
    'not_comparable','newly_observed_test','test_not_observed_in_latest_run'])
def test_review(label):
    assert target(device(findings=[label]))['priority']=='P1'


def test_stable():
    assert target(device())['priority']=='P2'


def test_incomplete_with_failure():
    assert target(device(status='incomplete_evidence',failed=1))['priority']=='P0'


def test_missing_baseline_and_skip():
    assert target(device(status='no_baseline'))['priority']=='P1'
    assert target(device(skipped=1))['priority']=='P1'


def test_empty():
    p=prioritize({'devices':[], 'limitations':'none'})
    assert p['summary']['missing_expected_devices']==6 and p['summary']['P1']==6


def test_database_report():
    engine=make_engine('sqlite://'); metadata.create_all(engine)
    try:
        for run,outcome,category in [('1','failed','simulator_boot'),('2','passed','none')]:
            row=dict(repository='iOS-framework',environment='iphone16pro',run_id=run,
                     artifact_id=run,total=1,report_files=1,passed=int(outcome=='passed'),
                     failed=int(outcome=='failed'),skipped=0)
            persist(engine,Execution.model_validate(row))
            save(engine,{'execution':row,'cases':[{'test_id':'a'*64,'outcome':outcome,'category':category}]})
        d=next(x for x in report(engine)['devices'] if x['environment']=='iphone16pro')
        assert d['priority']=='P1' and d['test_targets'][0]['reason']=='recovered_infrastructure_signature'
    finally: engine.dispose()
