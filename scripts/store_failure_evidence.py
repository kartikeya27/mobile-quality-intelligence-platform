"""Local operator command for classified evidence retention."""
import argparse
import json
import os
from pathlib import Path
from sqlalchemy import select, func
from backend.store import make_engine
from backend.evidence_store import migrate, persist_report, evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('migrate')
    p = sub.add_parser('import'); p.add_argument('report', type=Path)
    sub.add_parser('status')
    args = parser.parse_args()
    if not os.environ.get('DATABASE_URL'):
        parser.error('DATABASE_URL is required; run inside the API container')
    engine = make_engine()
    try:
        if args.command == 'migrate':
            migrate(engine)
            result = {'table':'failure_evidence','status':'ready'}
        elif args.command == 'import':
            with args.report.open('rb') as f:
                raw = f.read(1_000_001)
            if len(raw) > 1_000_000:
                raise ValueError('Report too large')
            result = persist_report(engine,json.loads(raw))
        else:
            with engine.connect() as conn:
                result = {'records':conn.execute(select(func.count()).select_from(evidence)).scalar_one()}
        print(json.dumps(result))
    finally:
        engine.dispose()

if __name__ == '__main__':
    main()
