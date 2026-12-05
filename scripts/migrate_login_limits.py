"""Apply the additive login admission migration to an explicit database."""
import json
import os
from backend.store import make_engine
from backend.login_limits import migrate_login_limits
from backend.security import status

if __name__ == '__main__':
    if not os.getenv('DATABASE_URL'):
        raise SystemExit('DATABASE_URL required')
    engine = make_engine()
    try:
        migrate_login_limits(engine)
        print(json.dumps(status(engine)))
    finally:
        engine.dispose()
