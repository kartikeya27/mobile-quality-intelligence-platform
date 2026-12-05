from backend.store import make_engine, metadata, persist
from backend.models import Execution
from backend.evidence_store import migrate, persist_report
from scripts.pending_failure_evidence import pending
from scripts.sync_failure_evidence import sync
import pytest


def row(run, failed=3):
    return dict(repository='iOS-framework',run_id=run,environment='iphone16pro',artifact_id='123',
                passed=6,failed=failed,skipped=1,total=7+failed,report_files=1)


def report(records):
    r=records[0]
    item={k:r[k] for k in ('repository','run_id','environment','artifact_id')}
    item.update(counts={k:r[k] for k in ('passed','failed','skipped')},classifications={'simulator_boot':r['failed']})
    return {'source':'classified_junit_evidence','evidence':[item],'errors':[]}


def test_pending_excludes_passing_and_saved():
    e=make_engine('sqlite://'); metadata.create_all(e); migrate(e)
    for r in (row('9'),row('10'),row('11',0),row('12')):
        persist(e,Execution.model_validate(r))
    persist_report(e,report([row('12')]))
    assert pending(e,1)=={'pending':2,'records':[row('10')]}
    assert pending(e,2)=={'pending':2,'records':[row('10'),row('9')]}
    e.dispose()


def test_import_and_second_run_empty():
    e=make_engine('sqlite://'); metadata.create_all(e); migrate(e)
    persist(e,Execution.model_validate(row('10')))
    run=sync(pending(e),report,lambda r:persist_report(e,r))
    assert run['inserted']==1 and not run['errors']
    assert sync(pending(e),report,lambda r:persist_report(e,r))['selected']==0
    e.dispose()


def test_independent_errors_and_success():
    def collector(records):
        if records[0]['run_id']=='10':
            return {'errors':[{'error':'secret text'}], 'evidence':[]}
        return report(records)
    result=sync({'pending':3,'records':[row('10'),row('9')]},collector,lambda r:{'inserted':1,'records':1})
    assert result['inserted']==1 and result['deferred_by_limit']==1
    assert len(result['errors'])==1 and 'secret text' not in str(result)


def test_reject_wrong_identity():
    def bad(records): return report([row('11')])
    result=sync({'pending':1,'records':[row('10')]},bad,lambda r:pytest.fail('must not persist'))
    assert result['errors'][0]['stage']=='collect'


def test_import_error_is_not_success():
    def bad(r): raise RuntimeError('credential text')
    result=sync({'pending':1,'records':[row('10')]},report,bad)
    assert result['inserted']==0 and result['errors'][0]['stage']=='persist'
    assert 'credential text' not in str(result)
