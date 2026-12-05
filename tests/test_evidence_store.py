import os
import uuid
import copy
import pytest
from sqlalchemy import delete, select, func
from backend.store import make_engine, metadata, executions, persist
from backend.models import Execution
from backend.evidence_store import migrate, persist_report, evidence

@pytest.fixture(params=['sqlite','postgresql'])
def sample(request):
    url = 'sqlite://' if request.param == 'sqlite' else os.getenv('TEST_DATABASE_URL')
    if not url:
        pytest.skip('TEST_DATABASE_URL not configured')
    engine=make_engine(url)
    metadata.create_all(engine)
    migrate(engine); migrate(engine)
    run=str(uuid.uuid4().int % 10**19)
    row=dict(repository='iOS-framework',run_id=run,environment='iphone16pro',artifact_id='123',passed=6,failed=3,skipped=1,total=10,report_files=1)
    persist(engine,Execution.model_validate(row))
    item={k:row[k] for k in ('repository','run_id','environment','artifact_id')}
    item.update(counts={'passed':6,'failed':3,'skipped':1},classifications={'simulator_boot':1,'session_creation':1,'webdriveragent_startup':1},recommended_checks=['UNTRUSTED_TEXT'])
    report={'source':'classified_junit_evidence','errors':[],'evidence':[item],'model_suggestions':[{'next_check':'UNTRUSTED_MODEL'}]}
    try:
        yield engine,report
    finally:
        with engine.begin() as c:
            c.execute(delete(evidence).where(evidence.c.run_id==run))
            c.execute(delete(executions).where(executions.c.run_id==run))
        engine.dispose()


def test_retention_idempotency(sample):
    e,r=sample
    assert persist_report(e,r)=={'inserted':1,'records':1}
    assert persist_report(e,r)=={'inserted':0,'records':1}
    with e.connect() as c:
        row=c.execute(select(evidence).where(evidence.c.run_id==r['evidence'][0]['run_id'])).mappings().one()
        assert row['failed']==3 and 'UNTRUSTED' not in str(row)
    bad=copy.deepcopy(r); bad['evidence'][0]['classifications']={'assertion':3}
    with pytest.raises(ValueError): persist_report(e,bad)


def test_reject_unreconciled_or_partial(sample):
    e,r=sample
    for change in ('artifact','counts','categories','errors'):
        bad=copy.deepcopy(r)
        if change=='artifact': bad['evidence'][0]['artifact_id']='456'
        elif change=='counts': bad['evidence'][0]['counts']['passed']=7
        elif change=='categories': bad['evidence'][0]['classifications']={'arbitrary_text':3}
        else: bad['errors']=[{'error':'missing'}]
        with pytest.raises(ValueError): persist_report(e,bad)
    with e.connect() as c:
        assert c.execute(select(func.count()).select_from(evidence).where(evidence.c.run_id==r['evidence'][0]['run_id'])).scalar_one()==0
