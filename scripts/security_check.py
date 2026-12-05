"""Local MQI security baseline. No dependency fixes, image pulls, or active attacks."""
import datetime as dt
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
MAX_JSON = 64 * 1024 * 1024


def count_int(value):
    if type(value) is not int or value < 0:
        raise ValueError('invalid finding count')
    return value


def findings(kind, doc):
    if not isinstance(doc, dict):
        raise ValueError('expected JSON object')
    if kind == 'bandit':
        if doc['errors'] or not isinstance(doc['results'], list):
            raise ValueError('Bandit could not scan all files')
        return sum(r['issue_severity'] in ('MEDIUM', 'HIGH') for r in doc['results'])
    if kind == 'pip':
        deps = doc['dependencies']
        if not isinstance(deps, list) or not deps:
            raise ValueError('empty dependency inventory')
        if any(d.get('skip_reason') for d in deps):
            raise ValueError('dependencies skipped by audit')
        if not all(isinstance(d['vulns'], list) for d in deps):
            raise ValueError('invalid vulnerabilities')
        return sum(len(d['vulns']) for d in deps)
    if kind == 'npm':
        if 'error' in doc:
            raise ValueError('npm audit error')
        counts = doc['metadata']['vulnerabilities']
        return count_int(counts['high']) + count_int(counts['critical'])
    if kind == 'trivy':
        # Trivy may omit Results for an image with no detected packages/findings.
        # Require a recognized image report; no silent acceptance of empty objects.
        if doc['SchemaVersion'] != 2 or doc['ArtifactType'] != 'container_image':
            raise ValueError('unexpected image report')
        results = doc.get('Results')
        if not isinstance(results, list) or not results:
            raise ValueError('no image scan results')
        return sum(v['Severity'] in ('HIGH', 'CRITICAL') for r in results for v in (r.get('Vulnerabilities') or []))
    raise ValueError('unknown scanner')


def scan_status(kind, code, doc):
    if code not in (0, 1):
        return {'status': 'error', 'reason': 'scanner exited unexpectedly', 'exit_code': code}
    try:
        n = findings(kind, doc)
    except (ValueError, TypeError, KeyError, AttributeError):
        return {'status': 'error', 'reason': 'invalid or incomplete scan report', 'exit_code': code}
    # A nonzero code without a gate finding is never a clean scan.
    if code != 0 and n == 0:
        return {'status': 'error', 'reason': 'nonzero exit without gate findings', 'exit_code': code}
    return {'status': 'fail' if n else 'pass', 'findings': n, 'exit_code': code}


def execute_scan(kind, label, args, out, cwd=ROOT, timeout=900):
    if not shutil.which(args[0]):
        return {'status': 'error', 'reason': f'missing executable: {args[0]}'}
    try:
        with (out / (label + '.json')).open('wb') as stdout, (out / (label + '.stderr.log')).open('wb') as stderr:
            p = subprocess.run(args, cwd=cwd, stdout=stdout, stderr=stderr, timeout=timeout, check=False)
        path = out / (label + '.json')
        if path.stat().st_size > MAX_JSON:
            raise ValueError('oversized report')
        doc = json.loads(path.read_text())
        return scan_status(kind, p.returncode, doc)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {'status': 'error', 'reason': 'scanner failed, timed out, or returned invalid JSON'}


def docker_output(*args):
    return subprocess.run(['docker', 'compose', *args], cwd=ROOT, capture_output=True, text=True, timeout=30, check=True).stdout.strip()


def runtime_inventory(out):
    # Only package names and versions, never docker inspect environment or .env.
    lines = docker_output('exec', '-T', 'api', 'python', '-m', 'pip', 'list', '--format=freeze').splitlines()
    pattern = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*==[A-Za-z0-9][A-Za-z0-9_.!+\-]*')
    if not lines or not all(pattern.fullmatch(line) for line in lines):
        raise ValueError('unexpected runtime package inventory')
    path = out / 'runtime-packages.txt'
    path.write_text('\n'.join(lines) + '\n')
    return path


def running_image(service):
    container_id = docker_output('ps', '-q', service)
    if not re.fullmatch(r'[0-9a-f]{12,64}', container_id):
        raise ValueError('expected exactly one running container')
    image = subprocess.run(['docker', 'inspect', '--format', '{{.Image}}', container_id], cwd=ROOT, capture_output=True, text=True, check=True, timeout=30).stdout.strip()
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', image):
        raise ValueError('unexpected image ID')
    return image


def request(path):
    conn = http.client.HTTPConnection('127.0.0.1', 8080, timeout=10)
    try:
        conn.request('GET', path)
        res = conn.getresponse()
        return res.status, {k.lower(): v for k, v in res.getheaders()}
    finally:
        conn.close()


def http_checks():
    try:
        health, _ = request('/api/health')
        protected = {path: request(path)[0] for path in ('/api/executions', '/api/trends', '/api/intelligence', '/api/auth/users', '/api/auth/audit')}
        home, headers = request('/')
        if health != 200 or home != 200:
            return {'status': 'error', 'reason': 'local health or frontend unavailable'}
        return {'status': 'pass' if all(v == 401 for v in protected.values()) else 'fail', 'protected_statuses': protected,
                'header_review_advisory': {name: name in headers for name in ('content-security-policy', 'x-content-type-options', 'x-frame-options', 'referrer-policy', 'permissions-policy')},
                'note': 'Header presence only, not policy correctness; HTTPS/HSTS not assessed on local HTTP.'}
    except (OSError, http.client.HTTPException):
        return {'status': 'error', 'reason': 'local HTTP request failed'}


def overall(checks):
    states = [v['status'] for v in checks.values()]
    return 'error' if 'error' in states else 'fail' if 'fail' in states else 'pass'


def main():
    os.umask(0o077)
    stamp = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out = Path.home() / 'Library/Logs/mobile-quality/security' / stamp
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    checks = {}
    def scan(kind, label, args, cwd=ROOT):
        print('Running ' + label + '...', file=sys.stderr, flush=True)
        checks[label] = execute_scan(kind, label, args, out, cwd)
    scan('bandit', 'python_static', ['bandit', '-r', 'backend', 'scripts', '-f', 'json', '-ll'])
    try:
        inventory = runtime_inventory(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        checks['python_runtime'] = {'status': 'error', 'reason': 'could not retrieve installed API dependency inventory'}
    else:
        scan('pip', 'python_runtime', ['pip-audit', '--no-deps', '--disable-pip', '-r', str(inventory), '-f', 'json'])
    if not (ROOT / 'frontend/package-lock.json').is_file():
        checks['npm_full'] = {'status': 'error', 'reason': 'frontend package-lock.json missing'}
    else:
        scan('npm', 'npm_full', ['npm', 'audit', '--json', '--audit-level=high'], ROOT / 'frontend')
    for service in ('api', 'web', 'db'):
        label = 'image_' + service
        try:
            image = running_image(service)
        except (OSError, ValueError, subprocess.SubprocessError):
            checks[label] = {'status': 'error', 'reason': 'running image not identified'}
        else:
            scan('trivy', label, ['trivy', 'image', '--image-src', 'docker', '--scanners', 'vuln', '--severity', 'HIGH,CRITICAL', '--exit-code', '1', '--format', 'json', '--timeout', '10m', image])
            checks[label]['image_id'] = image
    checks['local_http'] = http_checks()
    summary = {'generated_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'gate': overall(checks), 'checks': checks,
               'limitations': ['Known vulnerability databases and static rules only; not a penetration test or production approval.', 'Python gate: all reported advisories; Bandit: medium/high; npm and Trivy: high/critical including unfixed findings.', 'npm includes development dependencies; runtime API inventory includes transitive dependencies.', 'Scanner error is not a pass. Raw reports are private and may contain source snippets.', 'No active DAST, secret-history scan or TLS validation.']}
    (out / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))
    print('Reports: ' + str(out))
    return {'pass': 0, 'fail': 1, 'error': 2}[summary['gate']]


if __name__ == '__main__':
    sys.exit(main())
