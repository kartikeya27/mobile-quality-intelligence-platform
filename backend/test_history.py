"""Persist bounded, classified case history; never store raw test names or failure text."""
from collections import Counter, defaultdict
from sqlalchemy import Column, ForeignKeyConstraint, Integer, String, Table, and_, select, func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from backend.store import executions, metadata
from backend.models import Execution
import re

KEYS = ('repository', 'run_id', 'environment')
CATEGORIES = {'simulator_boot', 'webdriveragent_startup', 'session_creation', 'synchronization_or_locator', 'assertion', 'unclassified'}
CASES = Table('test_case_history', metadata,
    Column('repository', String(40), primary_key=True),
    Column('run_id', String(20), primary_key=True),
    Column('environment', String(60), primary_key=True),
    Column('test_id', String(64), primary_key=True),
    Column('artifact_id', String(20), nullable=False),
    Column('outcome', String(10), nullable=False),
    Column('category', String(40), nullable=False),
    ForeignKeyConstraint(list(KEYS), ['executions.'+k for k in KEYS]))


def migrate(engine):
    CASES.create(engine, checkfirst=True)


def pending(engine, limit):
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('Invalid limit')
    match = and_(*(CASES.c[k] == executions.c[k] for k in KEYS))
    missing = ~select(CASES.c.test_id).where(match).exists()
    with engine.connect() as c:
        n = c.scalar(select(func.count()).select_from(executions).where(missing))
        rows = c.execute(select(executions).where(missing).order_by(func.length(executions.c.run_id).desc(), executions.c.run_id.desc(), executions.c.repository, executions.c.environment).limit(limit)).mappings()
        return {'pending': n, 'records': [dict(x) for x in rows]}


def save(engine, report):
    r = Execution.model_validate(report['execution']).model_dump()
    cases = report['cases']
    if not isinstance(cases, list) or not 1 <= len(cases) <= 10000 or len(cases) != r['total']:
        raise ValueError('Invalid case count')
    clean = []
    seen = set()
    for item in cases:
        if set(item) != {'test_id','outcome','category'}:
            raise ValueError('Invalid case fields')
        ident, outcome, category = (item[k] for k in ('test_id','outcome','category'))
        if not isinstance(ident,str) or not re.fullmatch('[0-9a-f]{64}',ident) or ident in seen:
            raise ValueError('Invalid or ambiguous test identity')
        if outcome not in ('passed','failed','skipped') or (category not in CATEGORIES if outcome=='failed' else category!='none'):
            raise ValueError('Invalid classification')
        seen.add(ident)
        clean.append({k:r[k] for k in (*KEYS,'artifact_id')} | item)
    counts = Counter(x['outcome'] for x in clean)
    if any(counts[k]!=r[k] for k in ('passed','failed','skipped')):
        raise ValueError('Count mismatch')
    condition = and_(*(executions.c[k]==r[k] for k in KEYS))
    match = and_(*(CASES.c[k]==r[k] for k in KEYS))
    with engine.begin() as c:
        actual = c.execute(select(executions).where(condition).with_for_update()).mappings().one_or_none()
        if actual is None or dict(actual)!=r:
            raise ValueError('Imported execution mismatch')
        insert = {'postgresql':pg_insert,'sqlite':sqlite_insert}[engine.dialect.name]
        # Atomic per-device snapshot. Concurrent retries cannot add duplicates.
        existing = c.execute(select(CASES).where(match)).mappings().all()
        if not existing:
            c.execute(insert(CASES).on_conflict_do_nothing(index_elements=[*KEYS,'test_id']), clean)
        stored = [dict(x) for x in c.execute(select(CASES).where(match)).mappings()]
        if sorted(stored,key=lambda x:x['test_id']) != sorted(clean,key=lambda x:x['test_id']):
            raise ValueError('Conflicting case history')
        return {'inserted':0 if existing else len(clean),'cases':len(clean)}


def assess(engine):
    # Latest 20 imported device runs; incomplete case snapshots are gaps.
    result = []
    with engine.connect() as c:
        groups = c.execute(select(executions.c.repository,executions.c.environment).distinct()).all()
        for repo, env in groups:
            latest = select(executions).where(executions.c.repository==repo,executions.c.environment==env).order_by(func.length(executions.c.run_id).desc(),executions.c.run_id.desc()).limit(20).subquery()
            match = and_(*(latest.c[k] == CASES.c[k] for k in KEYS))
            stmt = select(latest, CASES.c.test_id, CASES.c.outcome, CASES.c.category, CASES.c.artifact_id.label('case_artifact_id')).select_from(latest.outerjoin(CASES, match))
            snapshots = {}
            for row in c.execute(stmt).mappings():
                snap = snapshots.setdefault(row['run_id'], {'run': {k: row[k] for k in ('artifact_id','total','passed','failed','skipped')}, 'cases': {}})
                if row['test_id'] is not None:
                    snap['cases'][row['test_id']] = {'outcome': row['outcome'], 'category': row['category'], 'artifact_id': row['case_artifact_id']}
            runs = sorted(snapshots, key=lambda r: (len(r), r))
            tests = defaultdict(dict)
            for run in runs:
                snap = snapshots[run]; counts = Counter(v['outcome'] for v in snap['cases'].values())
                if (len(snap['cases']) != snap['run']['total'] or any(counts[k] != snap['run'][k] for k in ('passed','failed','skipped')) or sum(counts[k] for k in ('passed','failed','skipped')) != len(snap['cases']) or any(v['artifact_id'] != snap['run']['artifact_id'] for v in snap['cases'].values())):
                    continue
                for tid, item in snap['cases'].items():
                    tests[tid][run] = item
            for tid, history in tests.items():
                eligible = transitions = recoveries = regressions = excluded = adjacent = passed = failed = 0
                previous = None
                for run in runs:
                    item=history.get(run)
                    if item is None or item['outcome']=='skipped' or (item['outcome']=='failed' and item['category'] not in ('assertion','synchronization_or_locator')):
                        excluded += 1
                        previous=None
                        continue
                    current=item['outcome']; eligible += 1
                    passed += int(current=='passed'); failed += int(current=='failed')
                    if previous is not None:
                        adjacent += 1
                        if previous!=current:
                            transitions += 1
                            recoveries += int(current=='passed')
                            regressions += int(current=='failed')
                    previous=current
                if eligible >= 3 and recoveries and regressions:
                    result.append({'repository':repo,'environment':env,'test_id':tid,'eligible_observations':eligible,'excluded_or_missing':excluded,'transitions':transitions,'status':'possible_flakiness','observed_run_ids':[r for r in runs if r in history], 'eligible_passes':passed, 'eligible_failures':failed, 'adjacent_eligible_pairs':adjacent, 'transition_rate_percent':round(100*transitions/adjacent,1), 'recoveries':recoveries, 'regressions':regressions})
    return {'candidates':sorted(result,key=lambda x:(-x['transitions'],x['repository'],x['environment'],x['test_id'])),'limitations':'Latest 20 imported runs per device, ordered by numeric run ID as a chronology proxy. Incomplete, missing, skipped, infrastructure and unknown outcomes break transitions. Transition rate is descriptive, not a probability. Different commits and configurations are not controlled; candidates are not confirmed flaky tests.'}
