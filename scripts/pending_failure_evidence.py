"""List imported failed executions whose classified evidence has not been saved."""
import argparse
import json
import os
from sqlalchemy import and_, func, select
from backend.store import executions, make_engine
from backend.evidence_store import evidence


def pending(engine, limit=10):
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('Limit must be 1–20')
    match = and_(*(executions.c[k] == evidence.c[k]
                   for k in ('repository', 'run_id', 'environment')))
    missing = ~select(evidence.c.run_id).where(match).exists()
    condition = and_(executions.c.failed > 0, missing)
    with engine.connect() as conn:
        total = conn.execute(select(func.count()).select_from(executions).where(condition)).scalar_one()
        rows = conn.execute(select(executions).where(condition).order_by(
            func.length(executions.c.run_id).desc(), executions.c.run_id.desc(),
            executions.c.repository, executions.c.environment).limit(limit)).mappings()
        return {'pending': total, 'records': [dict(row) for row in rows]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--limit', type=int, choices=range(1, 21), default=10)
    args = p.parse_args()
    if not os.environ.get('DATABASE_URL'):
        p.error('DATABASE_URL is required; run in the API container')
    engine = make_engine()
    try:
        print(json.dumps(pending(engine, args.limit)))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
