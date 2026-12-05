"""Print a read-only risk-based test prioritization report."""
import json
import os
from backend.store import make_engine
from backend.risk_selection import report


def main():
    if not os.environ.get('DATABASE_URL'):
        raise SystemExit('Run in the API container with DATABASE_URL configured.')
    engine = make_engine()
    try:
        print(json.dumps(report(engine), indent=2))
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
