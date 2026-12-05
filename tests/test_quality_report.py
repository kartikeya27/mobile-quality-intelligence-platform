from sqlalchemy import create_engine
from backend.store import metadata
from backend.evidence_store import migrate as migrate_evidence
from backend.test_history import migrate as migrate_cases
from backend.intelligence import snapshot
from scripts.quality_report import render, run_link


def test_empty_db_report():
    engine = create_engine('sqlite://')
    try:
        metadata.create_all(engine)
        migrate_evidence(engine)
        migrate_cases(engine)
        html = render(snapshot(engine))
        assert '<!DOCTYPE html>' in html
        assert 'Not available' in html
        assert 'P1: 6' in html
        assert 'No records in this dataset.' in html
        assert 'Not release approval' in html
    finally:
        engine.dispose()


def test_workflow_link_allowlist():
    assert 'https://github.com/kartikeya27/iOS-framework/actions/runs/123' in run_link('iOS-framework','123')
    assert '<a ' not in run_link('evil/repo','123')
    assert '<a ' not in run_link('iOS-framework','javascript:alert(1)')
    assert '&lt;' in run_link('iOS-framework','<script>')


def test_report_escapes_text_and_preserves_scope():
    data = {'generated_at':'<script>alert(1)</script>','observations':{'passed':9,'failed':1,'skipped':2},
            'regression':{'new_regression_candidates':1,'recovered_infrastructure_signatures':0},
            'risk':{'P0':1,'P1':0,'P2':0,'missing_expected_devices':0}, 'classifications':{'assertion':1},
            'flaky_count':0,'evidence_records':1,'devices':[], 'recent_evidence':[], 'limitations':['<img src=x onerror=alert(1)>']}
    html = render(data)
    assert '90.00%' in html and '<strong>12</strong>' in html
    assert '<script>' not in html and '<img src=x' not in html
    assert '&lt;script&gt;' in html and '&lt;img' in html
    assert 'No model inference' in html
    assert 'Content-Security-Policy' in html
