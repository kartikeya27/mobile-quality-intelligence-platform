"""Read-only release risk and recurring classified signatures; no causal or predictive claims."""
from collections import defaultdict
from .risk_selection import EXPECTED
from .evidence_store import CATEGORIES

POLICY_VERSION = 1


def release_advisories(regression, risk, flaky):
    devices = {(d['repository'], d['environment']): d for d in regression['devices']}
    priorities = {(d['repository'], d['environment']): d for d in risk['devices']}
    result = []
    for repo in sorted({r for r, _ in EXPECTED}):
        expected = sorted(e for r, e in EXPECTED if r == repo)
        present = [devices[(repo, e)] for e in expected if (repo, e) in devices]
        missing = [e for e in expected if (repo, e) not in devices]
        runs = {d['latest_run_id'] for d in present}
        coherent = not missing and len(runs) == 1
        incomplete = [d['environment'] for d in present if not d['latest_evidence_complete']]
        uncomparable = [d['environment'] for d in present if d['status'] != 'compared']
        failures = sum(d['latest_counts']['failed'] for d in present)
        skips = sum(d['latest_counts']['skipped'] for d in present)
        no_executed = [d['environment'] for d in present if not (d['latest_counts']['passed'] + d['latest_counts']['failed'])]
        candidates = sum(c['repository'] == repo and c['environment'] in expected for c in flaky['candidates'])
        review = [d['environment'] for d in present if priorities[(repo, d['environment'])]['priority'] != 'P2']
        reasons = []
        if failures: reasons.append('observed_failures')
        if missing: reasons.append('missing_expected_devices')
        if len(runs) > 1: reasons.append('mixed_workflow_runs')
        if incomplete: reasons.append('incomplete_case_evidence')
        if uncomparable: reasons.append('no_comparable_baseline')
        if no_executed: reasons.append('no_executed_tests_on_device')
        if skips: reasons.append('skipped_tests')
        if candidates: reasons.append('historical_flaky_candidates')
        if review: reasons.append('investigation_priorities_present')
        if failures:
            level = 'high'
            action = 'Investigate observed failures and rerun the full expected device matrix.'
        elif not coherent or incomplete or uncomparable or no_executed:
            level = 'unknown'
            action = 'Import a complete comparable device matrix before assessing release risk.'
        elif skips or candidates or review:
            level = 'elevated'
            action = 'Review skips, historical instability and investigation priorities; retain full coverage.'
        else:
            level = 'lower_observed_risk'
            action = 'Continue full regression and independent release checks.'
        result.append({'repository': repo, 'level': level, 'reasons': reasons,
            'action': action, 'expected_devices': len(expected), 'observed_devices': len(present),
            'complete_case_devices': len(present)-len(incomplete), 'comparable_devices': len(present)-len(uncomparable),
            'coherent_run_id': next(iter(runs)) if coherent else None, 'missing_devices': missing,
            'incomplete_devices': incomplete, 'latest_device_failures': failures,
            'latest_device_skips': skips, 'historical_flaky_candidates': candidates,
            'device_runs': [{'environment': d['environment'], 'run_id': d['latest_run_id']} for d in present]})
    return result


def signature_groups(rows):
    groups = defaultdict(list)
    invalid = 0
    for row in rows:
        cats = row['classifications']
        if (not isinstance(cats, dict) or not cats or not set(cats) <= CATEGORIES
                or any(type(v) is not int or v <= 0 for v in cats.values())
                or sum(cats.values()) != row['failed']):
            invalid += 1
            continue
        for cat, count in cats.items():
            groups[(row['repository'], cat)].append({
                'environment': row['environment'], 'run_id': row['run_id'],
                'artifact_id': row['artifact_id'], 'failures': count})
    result = []
    for (repo, cat), items in groups.items():
        run_count = len({i['run_id'] for i in items})
        result.append({'repository': repo, 'category': cat,
            'failures': sum(i['failures'] for i in items), 'distinct_workflows': run_count,
            'distinct_devices': len({i['environment'] for i in items}),
            'recurring': run_count >= 2, 'evidence': items[:5]})
    return {'window': 'up_to_30_recent_failed_device_artifacts_across_repositories',
        'records_examined': len(rows), 'invalid_records': invalid,
        'groups': sorted(result, key=lambda g: (-g['distinct_workflows'], -g['failures'], g['repository'], g['category']))}


def advisory(regression, risk, flaky, recent):
    return {'policy_version': POLICY_VERSION,
        'releases': release_advisories(regression, risk, flaky),
        'signature_groups': signature_groups(recent),
        'limitations': ['Ordinal advisory risk, not a trained prediction, probability or release approval.',
            'Latest imported device results are not guaranteed to be the latest CI results or the same commit; mixed workflow IDs are not a complete release matrix.',
            'Groups share a coarse classified category, not necessarily the same underlying defect. Only up to 30 recent failure evidence records are included.',
            'Flakiness candidates do not control for commit, rerun or configuration changes. Full test suites remain required.']}
