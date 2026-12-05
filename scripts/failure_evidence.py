"""Read-only failure evidence from imported GitHub Actions JUnit artifacts."""
import argparse
from collections import Counter
import json
from pathlib import Path, PurePosixPath
import re
import tempfile
import urllib.request
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring
from backend.models import Execution
from scripts.sync_github import OWNER, WORKFLOWS, gh_json, download, MAX_ARCHIVE

MAX_XML = 2_000_000
MAX_INPUT = 1_000_000
CHECKS = {
    'simulator_boot': 'Verify simulator boot completion and readiness before opening Appium sessions.',
    'webdriveragent_startup': 'Inspect WebDriverAgent startup and Xcode diagnostic logs; verify the status endpoint.',
    'session_creation': 'Inspect Appium session creation and driver logs; reproduce with the same device configuration.',
    'synchronization_or_locator': 'Review the failing wait condition and element locator against the observed UI.',
    'assertion': 'Inspect the expected and actual application behavior; reproduce before attributing a defect.',
    'unclassified': 'Review the original JUnit failure and job diagnostics before assigning a cause.',
}


def classify(failure):
    # Never persist raw messages, stack traces, test names, paths, or XML properties.
    typ = failure.get('type', '').lower()
    detail = (failure.get('message', '') + '\n' + (failure.text or '')).lower()
    session = 'sessionnotcreated' in typ or 'unable to start a new session' in detail or 'could not start a new session' in detail
    if session and ('failed to finish booting' in detail or 'simulator' in detail and 'boot' in detail and 'timeout' in detail):
        return 'simulator_boot'
    if session and ('webdriveragent' in detail or 'wda launch' in detail):
        return 'webdriveragent_startup'
    if session or any(k in typ for k in ('unreachablebrowser', 'connectexception')):
        return 'session_creation'
    if any(k in typ for k in ('timeout', 'nosuchelement', 'staleelement', 'elementnotinteractable')):
        return 'synchronization_or_locator'
    if 'assert' in typ:
        return 'assertion'
    return 'unclassified'


def read_evidence(path):
    if path.stat().st_size > MAX_ARCHIVE:
        raise ValueError('Archive too large')
    counts = Counter(passed=0, failed=0, skipped=0)
    categories = Counter()
    with ZipFile(path) as archive:
        entries = [x for x in archive.infolist() if not x.is_dir() and
                   PurePosixPath(x.filename).name.startswith('TEST-') and x.filename.endswith('.xml')]
        if len(entries) > 500 or len({x.filename for x in entries}) != len(entries):
            raise ValueError('Invalid report inventory')
        aggregate = {PurePosixPath(x.filename).parent for x in entries if PurePosixPath(x.filename).name == 'TEST-TestSuite.xml'}
        entries = [x for x in entries if not any(PurePosixPath(x.filename).is_relative_to(p / 'junitreports') for p in aggregate)]
        if not entries or sum(x.file_size for x in entries) > MAX_XML * 5:
            raise ValueError('Missing or oversized XML inventory')
        for entry in entries:
            if entry.file_size > MAX_XML:
                raise ValueError('XML report too large')
            with archive.open(entry) as f:
                raw = f.read(MAX_XML + 1)
            if len(raw) > MAX_XML:
                raise ValueError('XML report too large')
            for case in fromstring(raw).iter('testcase'):
                error = case.find('failure')
                if error is None:
                    error = case.find('error')
                if error is not None:
                    counts['failed'] += 1
                    categories[classify(error)] += 1
                elif case.find('skipped') is not None:
                    counts['skipped'] += 1
                else:
                    counts['passed'] += 1
    return dict(counts), dict(sorted(categories.items())), len(entries)


def collect(records, get_json=gh_json, fetch=download):
    unique = {}
    for item in records:
        r = Execution.model_validate(item).model_dump()
        key = (r['repository'], r['run_id'], r['environment'])
        if key in unique and unique[key] != r:
            raise ValueError('Conflicting execution identity')
        unique[key] = r
    if len(unique) > 100:
        raise ValueError('Select no more than 100 device records')
    evidence, errors = [], []
    inventories = {}
    for r in unique.values():
        if not r['failed']:
            continue
        repo, run, env, aid = (r[k] for k in ('repository', 'run_id', 'environment', 'artifact_id'))
        identity = dict(repository=repo, run_id=run, environment=env, artifact_id=aid)
        try:
            names = WORKFLOWS[repo][1]
            expected = [name for name, value in names.items() if value == env]
            if len(expected) != 1:
                raise ValueError('Unsupported environment')
            if (repo, run) not in inventories:
                pages = get_json(['api', f'repos/{OWNER}/{repo}/actions/runs/{run}/artifacts?per_page=100', '--paginate', '--slurp'])
                inventories[repo, run] = [a for p in pages for a in p['artifacts']]
            matches = [a for a in inventories[repo, run] if a.get('name') == expected[0] and not a.get('expired')]
            if len(matches) != 1 or str(matches[0].get('id')) != aid:
                raise ValueError('Artifact identity missing, ambiguous, expired, or changed')
            size = matches[0].get('size_in_bytes')
            if type(size) is not int or not 0 < size <= MAX_ARCHIVE:
                raise ValueError('Invalid artifact size')
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'artifact.zip'
                fetch(repo, aid, path)
                counts, categories, files = read_evidence(path)
            if any(counts[k] != r[k] for k in counts) or files != r['report_files']:
                raise ValueError('Artifact counts differ from imported record')
            evidence.append({**identity, 'workflow_url': f'https://github.com/{OWNER}/{repo}/actions/runs/{run}',
                             'counts': counts, 'classifications': categories,
                             'recommended_checks': [CHECKS[c] for c in categories]})
        except Exception as exc:
            # Do not echo remote exception messages; they may contain sensitive data.
            errors.append({**identity, 'error': type(exc).__name__})
    return {'source': 'classified_junit_evidence', 'evidence': evidence, 'errors': errors,
            'limitations': 'Classifications are observed failure signatures, not confirmed root causes. Missing evidence is not a pass. No raw failure messages are retained.'}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('Redirect not allowed')


def request_model(model, evidence):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}', model):
        raise ValueError('Invalid model name')
    # Model sees only known identifiers, counts, and enumerated categories.
    data = [{'evidence_id': str(i), 'repository': r['repository'], 'environment': r['environment'],
             'classifications': r['classifications']} for i, r in enumerate(evidence)]
    schema = {'type': 'object', 'properties': {'suggestions': {'type': 'array', 'minItems': 1, 'maxItems': len(data),
              'items': {'type': 'object', 'properties': {'evidence_id': {'type': 'string', 'enum': [r['evidence_id'] for r in data]},
              'next_check': {'type': 'string', 'minLength': 1, 'maxLength': 500}},
              'required': ['evidence_id', 'next_check'], 'additionalProperties': False}}},
              'required': ['suggestions'], 'additionalProperties': False}
    body = {'model': model, 'stream': False, 'format': schema, 'options': {'temperature': 0, 'num_predict': 800},
            'system': 'You are a mobile quality analyst. Use observed failure signatures only. Suggest tentative diagnostic checks, not commands, confirmed causes, credentials, or disabling checks.',
            'prompt': json.dumps({'schema': schema, 'evidence': data})}
    req = urllib.request.Request('http://127.0.0.1:11434/api/generate', data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'}, method='POST')
    with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(req, timeout=180) as response:
        raw = response.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError('Model response too large')
    return json.loads(json.loads(raw)['response'])


def enrich(report, model, request=request_model):
    if not model or not report['evidence']:
        return report
    try:
        suggestions = request(model, report['evidence'])['suggestions']
        if not isinstance(suggestions, list) or not 1 <= len(suggestions) <= len(report['evidence']):
            raise ValueError('Invalid suggestions')
        seen, clean = set(), []
        allowed = {str(i) for i in range(len(report['evidence']))}
        for s in suggestions:
            eid, check = s['evidence_id'], s['next_check']
            if eid not in allowed or eid in seen or not isinstance(check, str) or not check.strip() or len(check) > 500:
                raise ValueError('Invalid suggestion')
            seen.add(eid)
            row = report['evidence'][int(eid)]
            clean.append({k: row[k] for k in ('repository', 'run_id', 'environment', 'artifact_id')} | {'next_check': check.strip()})
        report.update(model_status='accepted_unverified_advice', model_suggestions=clean)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        report.update(model_status='unavailable_or_invalid', model_error_type=type(exc).__name__)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('history', type=Path)
    p.add_argument('--model')
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    with args.history.open('rb') as f:
        raw = f.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError('History too large')
    records = json.loads(raw)
    if not isinstance(records, list):
        raise ValueError('History must be a list')
    report = enrich(collect(records), args.model)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'evidence_records': len(report['evidence']), 'errors': report['errors'], 'model_status': report.get('model_status', 'not_requested_or_no_evidence')}, indent=2))
    raise SystemExit(1 if report['errors'] or (args.model and report.get('model_status') == 'unavailable_or_invalid') else 0)


if __name__ == '__main__':
    main()
