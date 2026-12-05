"""Persist only validated, classified evidence, not raw logs or model advice."""
from datetime import datetime, timezone
from sqlalchemy import (MetaData, Table, Column, String, Integer, DateTime, JSON,
                        ForeignKeyConstraint, select)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from backend.store import executions

metadata = MetaData()
evidence = Table('failure_evidence', metadata,
    Column('repository', String(40), primary_key=True),
    Column('run_id', String(20), primary_key=True),
    Column('environment', String(60), primary_key=True),
    Column('artifact_id', String(20), nullable=False),
    Column('passed', Integer, nullable=False),
    Column('failed', Integer, nullable=False),
    Column('skipped', Integer, nullable=False),
    Column('classifications', JSON, nullable=False),
    Column('classifier_version', Integer, nullable=False),
    Column('collected_at', DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(['repository','run_id','environment'],
                         [executions.c.repository,executions.c.run_id,executions.c.environment]))
KEYS = ('repository', 'run_id', 'environment')
CATEGORIES = frozenset(('session_creation','simulator_boot','webdriveragent_startup',
                        'synchronization_or_locator','assertion','unclassified'))


def migrate(engine):
    metadata.create_all(engine)


def identity(table, row):
    from sqlalchemy import and_
    return and_(*(table.c[k] == row[k] for k in KEYS))


def normalize(row):
    from pydantic import TypeAdapter
    from backend.models import Repository
    import re
    if not isinstance(row, dict):
        raise ValueError('Invalid evidence row')
    v = {k: row[k] for k in (*KEYS, 'artifact_id')}
    TypeAdapter(Repository).validate_python(v['repository'])
    for k in ('run_id','artifact_id'):
        if not isinstance(v[k],str) or not re.fullmatch(r'[0-9]{1,20}', v[k]):
            raise ValueError('Invalid evidence identity')
    if not isinstance(v['environment'],str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,60}',v['environment']):
        raise ValueError('Invalid environment')
    counts, cats = row['counts'], row['classifications']
    if not isinstance(counts,dict) or set(counts) != {'passed','failed','skipped'} or any(type(n) is not int or not 0 <= n <= 1000000 for n in counts.values()):
        raise ValueError('Invalid counts')
    if not isinstance(cats,dict) or not cats or not set(cats) <= CATEGORIES or any(type(n) is not int or n <= 0 for n in cats.values()) or counts['failed'] <= 0 or sum(cats.values()) != counts['failed']:
        raise ValueError('Invalid classification totals')
    return {**v, **counts, 'classifications':cats, 'classifier_version':1}


def persist_report(engine, report):
    if not isinstance(report,dict) or report.get('source') != 'classified_junit_evidence' or report.get('errors') != []:
        raise ValueError('Only complete classified evidence reports can be imported')
    rows = report.get('evidence')
    if not isinstance(rows,list) or not 1 <= len(rows) <= 100:
        raise ValueError('Expected 1–100 classified evidence records')
    values = [normalize(r) for r in rows]
    if len({tuple(v[k] for k in KEYS) for v in values}) != len(values):
        raise ValueError('Duplicate report identity')
    fn = {'postgresql':pg_insert,'sqlite':sqlite_insert}[engine.dialect.name]
    inserted = 0
    with engine.begin() as conn:
        for v in values:
            execution = conn.execute(select(executions).where(identity(executions,v))).mappings().one_or_none()
            if execution is None or any(execution[k] != v[k] for k in ('artifact_id','passed','failed','skipped')):
                raise ValueError('Evidence does not match imported execution')
            statement = fn(evidence).values(**v,collected_at=datetime.now(timezone.utc)).on_conflict_do_nothing(index_elements=list(KEYS)).returning(evidence.c.run_id)
            if conn.execute(statement).scalar_one_or_none() is not None:
                inserted += 1
            else:
                old = conn.execute(select(evidence).where(identity(evidence,v))).mappings().one()
                if any(old[k] != val for k,val in v.items()):
                    raise ValueError('Conflicting stored evidence')
    return {'inserted':inserted,'records':len(values)}
