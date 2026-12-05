"""Apply only the additive session schema migration."""
import os
import json
from backend.store import make_engine
from backend.security import status
from backend.auth import migrate_sessions

if __name__=='__main__':
    if not os.getenv('DATABASE_URL'):
        raise SystemExit('DATABASE_URL required')
    engine=make_engine()
    try:
        migrate_sessions(engine)
        print(json.dumps(status(engine)))
    finally:
        engine.dispose()
