"""Conservative, deterministic test prioritization; never removes tests from CI."""
from collections import Counter
from backend.regression import report as regression_report

EXPECTED = {
    ('Android-framework', 'api34'), ('Android-framework', 'api35'),
    ('EspressoFramework', 'api34'), ('EspressoFramework', 'api35'),
    ('iOS-framework', 'iphone16'), ('iOS-framework', 'iphone16pro'),
}
RULES = {
    'new_regression_candidate': (0, 'rerun_test_and_review_changes'),
    'persistent_test_failure': (0, 'investigate_persistent_test_failure'),
    'current_infrastructure_failure': (0, 'verify_device_infrastructure_then_rerun'),
    'persistent_infrastructure_failure': (0, 'verify_device_infrastructure_then_rerun'),
    'current_unclassified_failure': (0, 'classify_failure_before_attribution'),
    'failure_without_comparable_baseline': (0, 'investigate_failure_and_establish_baseline'),
    'recovered_infrastructure_signature': (1, 'repeat_infrastructure_readiness_and_recovery_check'),
    'recovered_test': (1, 'repeat_recovered_test'),
    'not_comparable': (1, 'review_noncomparable_outcomes'),
    'newly_observed_test': (1, 'establish_test_baseline'),
    'test_not_observed_in_latest_run': (1, 'review_missing_test_coverage'),
}


def prioritize(regression):
    devices = []
    for d in regression['devices']:
        reasons = set()
        targets = []
        priority = 2
        status = d['status']
        counts = d['latest_counts']
        if counts['failed']:
            priority = 0
            reasons.add('current_failures_require_investigation')
        if status != 'compared':
            priority = min(priority, 1)
            reasons.add(status)
        if counts['skipped']:
            priority = min(priority, 1)
            reasons.add('review_skipped_tests')
        for f in d['findings']:
            label = f['status']
            level, action = RULES.get(label, (1, 'review_unrecognized_transition'))
            priority = min(priority, level)
            reasons.add(label)
            targets.append({'test_id': f['test_id'], 'priority': f'P{level}',
                            'reason': label, 'action': action})
        if not reasons:
            reasons.add('maintain_standard_regression_coverage')
        devices.append({'repository': d['repository'], 'environment': d['environment'],
                        'latest_run_id': d['latest_run_id'], 'baseline_run_id': d['baseline_run_id'],
                        'priority': f'P{priority}', 'reasons': sorted(reasons),
                        'test_targets': sorted(targets, key=lambda t: (t['priority'], t['test_id'])),
                        'execution_policy': 'retain_full_suite'})
    present = {(d['repository'], d['environment']) for d in devices}
    for repo, env in sorted(EXPECTED - present):
        devices.append({'repository': repo, 'environment': env, 'latest_run_id': None,
                        'baseline_run_id': None, 'priority': 'P1', 'reasons': ['missing_device_history'],
                        'test_targets': [], 'execution_policy': 'retain_full_suite'})
    devices.sort(key=lambda d: (d['priority'], d['repository'], d['environment']))
    levels = Counter(d['priority'] for d in devices)
    return {'source': 'classified_case_history_prioritization', 'policy_version': 1,
            'summary': {'devices': len(devices), 'P0': levels['P0'], 'P1': levels['P1'],
                        'P2': levels['P2'], 'test_targets': sum(len(d['test_targets']) for d in devices),
                        'missing_expected_devices': len(EXPECTED - present), 'tests_excluded': 0},
            'devices': devices,
            'limitations': [regression['limitations'],
                            'Priorities are heuristic investigation order, not probabilities or release approval.',
                            'Test IDs are hashes, not executable selectors. No test is removed or automatically rerun.',
                            'Expected device matrix is the six currently configured environments; update it when the matrix changes.']}


def report(engine):
    return prioritize(regression_report(engine))
