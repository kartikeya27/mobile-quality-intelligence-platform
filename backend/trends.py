"""Run-level historical metrics with explicit device coverage."""
from collections import defaultdict
from sqlalchemy import select, func
from .store import executions

ENVIRONMENTS = {
    'Android-framework': ('api34', 'api35'),
    'iOS-framework': ('iphone16', 'iphone16pro'),
    'EspressoFramework': ('api34', 'api35'),
}

def summarize_runs(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[(row['repository'], row['run_id'])].append(row)
    points = []
    for (repo, run), records in groups.items():
        expected = set(ENVIRONMENTS[repo])
        by_env = {r['environment']: r for r in records if r['environment'] in expected}
        counts = {key: sum(r[key] for r in by_env.values()) for key in ('passed', 'failed', 'skipped', 'total')}
        executed = counts['passed'] + counts['failed']
        points.append({'repository': repo, 'run_id': run, **counts,
                       'environments': sorted(by_env), 'missing_environments': sorted(expected - by_env.keys()),
                       'complete': expected == by_env.keys(),
                       'pass_rate': round(100 * counts['passed'] / executed, 2) if executed else None})
    return sorted(points, key=lambda r: (r['repository'], int(r['run_id'])))

def trends(engine, repository=None, limit=20):
    rows = []
    with engine.connect() as conn:
        for repo in ([repository] if repository else ENVIRONMENTS):
            # IDs are numeric strings; avoid lexical ordering mistakes and integer overflow.
            recent = select(executions.c.run_id).where(executions.c.repository == repo,
                        executions.c.environment.in_(ENVIRONMENTS[repo])).group_by(executions.c.run_id).order_by(
                        func.length(executions.c.run_id).desc(), executions.c.run_id.desc()).limit(limit).subquery()
            rows.extend(dict(r) for r in conn.execute(select(executions).where(
                executions.c.repository == repo, executions.c.run_id.in_(select(recent.c.run_id)))).mappings())
    return summarize_runs(rows)

def latest_complete(points):
    return list({p['repository']: p for p in points if p['complete']}.values())

def assess(points):
    """Advisory hypotheses only; no raw evidence, causal inference or auto-remediation."""
    latest = latest_complete(points)
    return [{'repository': p['repository'], 'run_id': p['run_id'],
             'status': 'failures_observed' if p['failed'] else ('no_executed_tests' if not p['passed'] else 'no_failures_observed'),
             'next_check': 'Inspect the linked device run and classified exceptions; reproduce before attributing cause.' if p['failed'] else 'Review skips and monitor subsequent runs; successful counts do not establish full coverage.',
             'failed': p['failed'], 'skipped': p['skipped']} for p in latest]
