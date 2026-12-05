from contextlib import asynccontextmanager
import hmac
import os
from fastapi import FastAPI, Header, HTTPException, Query, Response, Depends
from sqlalchemy import text
from .models import Execution, Repository
from .store import make_engine, metadata, persist, list_executions, Conflict
from .trends import trends, latest_complete, assess

def create_app(engine=None, token=None, *, auth_key=None, require_user_auth=False, secure_cookie=False):
    engine = engine if engine is not None else make_engine()
    @asynccontextmanager
    async def lifespan(app):
        from .test_history import migrate as migrate_history
        from .evidence_store import migrate as migrate_evidence

        metadata.create_all(engine)
        migrate_history(engine)
        migrate_evidence(engine)
        yield
    app = FastAPI(title='Mobile Quality Intelligence', version='0.2.0', lifespan=lifespan)

    from .auth import install_auth
    read_access = install_auth(app, engine, auth_key, require_user_auth, secure_cookie)

    from .intelligence import install_intelligence
    install_intelligence(app, engine, read_access, require_user_auth)

    @app.get('/api/health')
    def health():
        with engine.connect() as conn:
            conn.execute(text('SELECT 1'))
        return {'status': 'ok'}

    @app.get('/api/executions', response_model=list[Execution], dependencies=[Depends(read_access)])
    def entries(repository: Repository | None = None, limit: int = Query(500, ge=1, le=1000)):
        return list_executions(engine, repository, limit)

    @app.get('/api/trends', dependencies=[Depends(read_access)])
    def historical(repository: Repository | None = None, limit: int = Query(20, ge=1, le=100)):
        points = trends(engine, repository, limit)
        return {'runs': points, 'latest_complete': latest_complete(points), 'assessment': assess(points)}

    @app.post('/api/executions', response_model=Execution, status_code=201)
    def ingest(entry: Execution, response: Response, authorization: str | None = Header(None)):
        expected = token if token is not None else os.getenv('INGEST_TOKEN', '')
        if not expected:
            raise HTTPException(503, 'API ingestion disabled; use local import CLI or configure INGEST_TOKEN')
        if not hmac.compare_digest((authorization or '').encode(), ('Bearer ' + expected).encode()):
            raise HTTPException(401, 'Unauthorized')
        try:
            created = persist(engine, entry)
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
        response.status_code = 201 if created else 200
        return entry
    from backend.observability import install_metrics
    install_metrics(app, security_engine=engine if auth_key and require_user_auth else None)

    return app

app = create_app(auth_key=os.getenv('MQI_JWT_SECRET'),
                 require_user_auth=os.getenv('MQI_REQUIRE_USER_AUTH', '0') == '1',
                 secure_cookie=os.getenv('MQI_SECURE_COOKIE', '0') == '1')
