"""Read-only classified intelligence, available only with enforced session auth."""
from collections import Counter
from datetime import datetime, timezone
from fastapi import Depends, HTTPException, Response
from sqlalchemy import select, func
from sqlalchemy.exc import SQLAlchemyError
from .evidence_store import evidence
from .test_history import CASES, assess
from .regression import report
from .risk_selection import prioritize
from .quality_advisory import advisory


def snapshot(engine):
    regression = report(engine)
    risk = prioritize(regression)
    flaky = assess(engine)
    categories = Counter()
    with engine.connect() as conn:
        observations = {row[0]: row[1] for row in conn.execute(
            select(CASES.c.outcome, func.count()).group_by(CASES.c.outcome))}
        count = 0
        for row in conn.execute(select(evidence.c.classifications)):
            count += 1
            categories.update(row[0])
        recent = [dict(row) for row in conn.execute(select(evidence.c.repository,
            evidence.c.run_id, evidence.c.environment, evidence.c.artifact_id,
            evidence.c.failed, evidence.c.classifications).order_by(
            func.length(evidence.c.run_id).desc(), evidence.c.run_id.desc(),
            evidence.c.repository, evidence.c.environment).limit(30)).mappings()]
    return {'generated_at': datetime.now(timezone.utc).isoformat(),
            'observations': {k: observations.get(k, 0) for k in ('passed','failed','skipped')},
            'evidence_records': count, 'classifications': dict(sorted(categories.items())),
            'recent_evidence': recent, 'regression': regression['summary'],
            'risk': risk['summary'], 'devices': [{k: d[k] for k in (
                'repository','environment','latest_run_id','baseline_run_id','priority',
                'reasons','execution_policy')} | {'target_count': len(d['test_targets'])}
                for d in risk['devices']], 'flaky_count': len(flaky['candidates']),
            'flaky_candidates': flaky['candidates'][:25],
            'quality_advisory': advisory(regression, risk, flaky, recent),
            'limitations': risk['limitations'] + [flaky['limitations'],
                'Historical observations and latest-run comparisons have different scopes. Sections are separate reads; imports may occur between them.',
                'No model inference is performed by this endpoint. Evidence and priorities are not release approval.']}


def install_intelligence(app, engine, read_access, required):
    from .ai_investigation import install_ai_investigation
    install_ai_investigation(app, engine, read_access, required)
    @app.get('/api/intelligence', dependencies=[Depends(read_access)])
    def intelligence(response: Response):
        if not required:
            raise HTTPException(503, 'Quality intelligence requires enforced authentication')
        response.headers['Cache-Control'] = 'no-store'
        try:
            return snapshot(engine)
        except SQLAlchemyError as exc:
            raise HTTPException(503, 'Quality intelligence data unavailable') from exc
