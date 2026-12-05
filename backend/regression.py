"""Read-only, evidence-aware comparisons of adjacent imported device runs."""
from collections import Counter, defaultdict
from sqlalchemy import and_, func, select
from backend.store import executions
from backend.test_history import CASES, KEYS

INFRA = {'simulator_boot', 'webdriveragent_startup', 'session_creation'}
ELIGIBLE = {'assertion', 'synchronization_or_locator'}
OUTCOMES = ('passed', 'failed', 'skipped')
LIMITATIONS = ('Latest two imported runs per repository/device, ordered by numeric run ID proxy. '
               'Missing runs outside the imported dataset are not visible. Commits, reruns and configuration '
               'changes are not controlled. Failure categories are observed signatures, not proven root causes. '
               'Test identities are hashes; candidates require investigation.')


def complete(snapshot):
    run, cases = snapshot['run'], snapshot['cases']
    counts = Counter(c['outcome'] for c in cases.values())
    return (len(cases) == run['total'] and sum(counts.values()) == sum(run[k] for k in OUTCOMES)
            and all(counts[k] == run[k] for k in OUTCOMES)
            and all(c['artifact_id'] == run['artifact_id'] for c in cases.values()))


def outcome(item):
    if item is None:
        return 'missing'
    if item['outcome'] != 'failed':
        return item['outcome']
    if item['category'] in INFRA:
        return 'infrastructure_failure'
    if item['category'] in ELIGIBLE:
        return 'test_failure'
    return 'unknown_failure'


def comparison(before, after):
    if before == 'passed' and after == 'test_failure':
        return 'new_regression_candidate'
    if before == 'test_failure' and after == 'test_failure':
        return 'persistent_test_failure'
    if before == 'test_failure' and after == 'passed':
        return 'recovered_test'
    if after == 'infrastructure_failure':
        return 'persistent_infrastructure_failure' if before == after else 'current_infrastructure_failure'
    if before == 'infrastructure_failure' and after == 'passed':
        return 'recovered_infrastructure_signature'
    if after == 'unknown_failure':
        return 'current_unclassified_failure'
    if after == 'test_failure':
        return 'failure_without_comparable_baseline'
    if before == 'missing':
        return 'newly_observed_test'
    if after == 'missing':
        return 'test_not_observed_in_latest_run'
    if 'skipped' in (before, after) or 'unknown_failure' in (before, after) or 'infrastructure_failure' in (before, after):
        return 'not_comparable'
    return 'stable_pass'


def report(engine):
    # One read statement provides a consistent snapshot even during imports.
    ranked = select(executions, func.row_number().over(
        partition_by=[executions.c.repository, executions.c.environment],
        order_by=[func.length(executions.c.run_id).desc(), executions.c.run_id.desc()]
    ).label('rank')).subquery()
    match = and_(*(ranked.c[k] == CASES.c[k] for k in KEYS))
    statement = select(ranked, CASES.c.test_id, CASES.c.outcome, CASES.c.category,
                       CASES.c.artifact_id.label('case_artifact_id')).select_from(
                           ranked.outerjoin(CASES, match)).where(ranked.c.rank <= 2)
    groups = defaultdict(dict)
    with engine.connect() as conn:
        for row in conn.execute(statement).mappings():
            key = (row['repository'], row['environment'])
            snap = groups[key].setdefault(row['rank'], {'run': {c.name: row[c.name] for c in executions.columns}, 'cases': {}})
            if row['test_id'] is not None:
                snap['cases'][row['test_id']] = {'outcome': row['outcome'], 'category': row['category'], 'artifact_id': row['case_artifact_id']}
    summary = Counter()
    devices = []
    for (repo, env), runs in sorted(groups.items()):
        latest, baseline = runs[1], runs.get(2)
        device = {'repository': repo, 'environment': env, 'latest_run_id': latest['run']['run_id'],
                  'baseline_run_id': baseline['run']['run_id'] if baseline else None,
                  'latest_artifact_id': latest['run']['artifact_id'],
                  'baseline_artifact_id': baseline['run']['artifact_id'] if baseline else None,
                  'latest_counts': {k: latest['run'][k] for k in OUTCOMES},
                  'latest_evidence_complete': complete(latest),
                  'baseline_evidence_complete': complete(baseline) if baseline else False,
                  'transitions': {}, 'findings': []}
        if not device['latest_evidence_complete'] or (baseline and not device['baseline_evidence_complete']):
            device['status'] = 'incomplete_evidence'
        elif baseline is None:
            device['status'] = 'no_baseline'
        else:
            device['status'] = 'compared'
            transitions = Counter()
            for tid in sorted(set(baseline['cases']) | set(latest['cases'])):
                old, new = baseline['cases'].get(tid), latest['cases'].get(tid)
                before, after = outcome(old), outcome(new)
                label = comparison(before, after)
                transitions[label] += 1
                if label != 'stable_pass':
                    device['findings'].append({'test_id': tid, 'status': label,
                        'baseline_outcome': before, 'latest_outcome': after,
                        'baseline_category': old['category'] if old else None,
                        'latest_category': new['category'] if new else None})
            device['transitions'] = dict(sorted(transitions.items()))
            summary.update(transitions)
        devices.append(device)
    return {'source': 'classified_case_history', 'summary': {
        'devices': len(devices), 'compared_devices': sum(d['status']=='compared' for d in devices),
        'incomplete_devices': sum(d['status']=='incomplete_evidence' for d in devices),
        'devices_without_baseline': sum(d['status']=='no_baseline' for d in devices),
        'new_regression_candidates': summary['new_regression_candidate'],
        'persistent_test_failures': summary['persistent_test_failure'],
        'recovered_tests': summary['recovered_test'],
        'current_infrastructure_failures': summary['current_infrastructure_failure']+summary['persistent_infrastructure_failure'],
        'recovered_infrastructure_signatures': summary['recovered_infrastructure_signature'],
        'current_unclassified_failures': summary['current_unclassified_failure'],
        'failures_without_comparable_baseline': summary['failure_without_comparable_baseline']},
        'devices': devices, 'limitations': LIMITATIONS}
