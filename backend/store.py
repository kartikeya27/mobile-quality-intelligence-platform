import os
from sqlalchemy import create_engine, MetaData, Table, Column, String, Integer, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from .models import Execution

metadata = MetaData()
executions = Table('executions', metadata,
    Column('repository', String(40), primary_key=True),
    Column('run_id', String(20), primary_key=True),
    Column('environment', String(60), primary_key=True),
    Column('artifact_id', String(20), nullable=False),
    *[Column(k, Integer, nullable=False) for k in ('passed','failed','skipped','total','report_files')])

def make_engine(url=None):
    url = url or os.getenv('DATABASE_URL', 'sqlite:///quality.db')
    return create_engine(url, connect_args={'check_same_thread': False} if url.startswith('sqlite') else {}, pool_pre_ping=True)

class Conflict(Exception):
    pass

def persist(engine, entry: Execution):
    values = entry.model_dump()
    insert_fn = {
        'postgresql': pg_insert,
        'sqlite': sqlite_insert
    }[engine.dialect.name]

    statement = (
        insert_fn(executions)
        .values(**values)
        .on_conflict_do_nothing(
            index_elements=[
                'repository',
                'run_id',
                'environment'
            ]
        )
        .returning(executions.c.run_id)
    )

    with engine.begin() as conn:
        if conn.execute(statement).scalar_one_or_none() is not None:
            return True

        row = conn.execute(select(executions).where(
            executions.c.repository == entry.repository,
            executions.c.run_id == entry.run_id,
            executions.c.environment == entry.environment
        )).mappings().one_or_none()

        if row is not None and dict(row) == values:
            return False

        raise Conflict(
            'Execution identity already exists with different results'
        )

def list_executions(engine, repository=None, limit=500):
    statement = select(executions).order_by(executions.c.repository, executions.c.environment, executions.c.run_id.desc()).limit(limit)
    if repository:
        statement = statement.where(executions.c.repository == repository)
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(statement).mappings()]
