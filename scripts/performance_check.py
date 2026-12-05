"""Bounded local MQI read-API load baseline; no model inference or data writes."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import getpass
import html
import http.client
import json
import math
import os
from pathlib import Path
import sys
import threading
import time

ROUTES = {
    'executions': '/api/executions?limit=100',
    'trends': '/api/trends?limit=20',
    'intelligence': '/api/intelligence',
}
MAX_BODY = 8 * 1024 * 1024


def request(conn, method, path, token=None, payload=None):
    headers = {'Accept': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        payload = json.dumps(payload).encode()
    conn.request(method, path, body=payload, headers=headers)
    response = conn.getresponse()
    data = response.read(MAX_BODY + 1)
    if len(data) > MAX_BODY:
        conn.close()
        raise ValueError('ResponseTooLarge')
    return response.status, data


def valid_payload(name, body):
    obj = json.loads(body)
    if name == 'executions':
        return isinstance(obj, list)
    if name == 'trends':
        return isinstance(obj, dict) and {'runs', 'latest_complete', 'assessment'} <= obj.keys()
    return isinstance(obj, dict) and {'observations', 'classifications', 'regression', 'risk', 'devices', 'flaky_count'} <= obj.keys()


def percentile(values, p):
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[max(0, math.ceil(p * len(ordered)) - 1)], 2)


def summarize(samples, expected, p95_limit, error_limit, min_samples):
    rows = {}
    for name in ROUTES:
        subset = [(latency, status) for route, latency, status in samples if route == name]
        good = [latency for latency, status in subset if status == '200']
        n = len(subset)
        rate = round(100 * (n - len(good)) / n, 4) if n else None
        p95 = percentile(good, .95)
        reasons = []
        if n != expected: reasons.append('incomplete_request_budget')
        if len(good) < min_samples: reasons.append('insufficient_success_samples')
        if rate is None or rate > error_limit: reasons.append('error_rate_exceeded_or_unavailable')
        if p95 is None or p95 > p95_limit: reasons.append('p95_exceeded_or_unavailable')
        rows[name] = {'attempted': n, 'successful': len(good), 'errors': n-len(good),
                      'error_rate_pct': rate, 'p50_ms': percentile(good, .50), 'p95_ms': p95,
                      'p99_ms': percentile(good, .99), 'max_ms': percentile(good, 1),
                      'outcomes': dict(Counter(status for _, status in subset)),
                      'gate': 'pass' if not reasons else 'fail', 'reasons': reasons}
    return rows


def run(port, username, password, users=4, rounds=15, pause=.25, duration=120,
        p95_limit=500, error_limit=0, min_samples=20):
    if not (1 <= users <= 8 and 1 <= rounds <= 50 and .2 <= pause <= 5 and 5 <= duration <= 120
            and 1 <= port <= 65535 and 1 <= min_samples <= users * rounds
            and math.isfinite(p95_limit) and p95_limit > 0 and 0 <= error_limit <= 100):
        raise ValueError('Invalid load bounds or thresholds')
    tokens, samples, setup_error, cleanup_errors = [], [], None, 0
    stop = threading.Event()
    elapsed = 0.0
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        # No retry: respect the existing login rate limiter.
        for _ in range(users):
            status, body = request(conn, 'POST', '/api/auth/login', payload={'username': username, 'password': password})
            if status != 200:
                setup_error = f'login_http_{status}'
                break
            token = json.loads(body).get('access_token')
            if not isinstance(token, str) or not token:
                setup_error = 'invalid_login_response'
                break
            tokens.append(token)
        if not setup_error:
            start = time.monotonic()
            deadline = start + duration
            def worker(index, token):
                client = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
                results = []
                names = list(ROUTES)
                # Rotate ordering to avoid giving one endpoint all cold-start requests.
                names = names[index % len(names):] + names[:index % len(names)]
                try:
                    for _ in range(rounds):
                        for name in names:
                            if stop.is_set() or time.monotonic() >= deadline:
                                return results
                            begin = time.perf_counter()
                            try:
                                status, body = request(client, 'GET', ROUTES[name], token)
                                outcome = str(status)
                                if status == 200 and not valid_payload(name, body):
                                    outcome = 'invalid_payload'
                                if status in (401, 403, 429):
                                    stop.set()
                            except (OSError, http.client.HTTPException, ValueError, TypeError):
                                outcome = 'transport_or_payload_error'
                                client.close()
                            results.append((name, (time.perf_counter()-begin)*1000, outcome))
                            if stop.wait(min(pause, max(0, deadline-time.monotonic()))):
                                return results
                    return results
                finally:
                    client.close()
            with ThreadPoolExecutor(max_workers=users) as pool:
                futures = [pool.submit(worker, i, token) for i, token in enumerate(tokens)]
                for f in futures:
                    samples.extend(f.result())
            elapsed = time.monotonic() - start
    except (OSError, http.client.HTTPException, ValueError, TypeError, AttributeError):
        setup_error = 'setup_or_runner_error'
    finally:
        conn.close()
        for token in tokens:
            client = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
            try:
                status, _ = request(client, 'POST', '/api/auth/logout', token)
                if status != 204: cleanup_errors += 1
            except (OSError, http.client.HTTPException, ValueError):
                cleanup_errors += 1
            finally:
                client.close()
    rows = summarize(samples, users * rounds, p95_limit, error_limit, min_samples)
    passed = not setup_error and not cleanup_errors and all(r['gate']=='pass' for r in rows.values())
    return {'generated_at': datetime.now(timezone.utc).isoformat(), 'target': f'http://127.0.0.1:{port}',
            'configuration': {'concurrent_sessions': users, 'rounds_per_session': rounds,
                              'pause_seconds': pause, 'load_window_seconds': duration,
                              'p95_limit_ms': p95_limit, 'max_error_rate_pct': error_limit,
                              'min_success_samples_per_route': min_samples},
            'load_elapsed_seconds': round(elapsed, 3), 'requests': len(samples),
            'throughput_rps': round(len(samples)/elapsed, 2) if elapsed else 0,
            'setup_error': setup_error, 'logout_errors': cleanup_errors, 'routes': rows,
            'gate': 'pass' if passed else 'fail',
            'limitations': ['Local closed-loop HTTP workload; sessions use one account, not distinct identities.',
                'Successful-response latency includes body read and JSON shape validation. Setup/login/logout excluded.',
                'P99 is descriptive and unstable with small samples. No production capacity or release approval implied.',
                'No inference, ingestion, or database mutation beyond normal session and audit lifecycle.',
                'Deadline stops new requests; in-flight network timeouts and cleanup can extend elapsed time.']}


def render(report):
    esc = lambda s: html.escape(str(s), quote=True)
    headings = ['Route','Requests','Errors','Error %','P50 ms','P95 ms','P99 ms','Gate']
    rows = ''.join('<tr>'+''.join('<td>'+esc(v if v is not None else 'N/A')+'</td>' for v in
                [name, r['attempted'], r['errors'], r['error_rate_pct'], r['p50_ms'], r['p95_ms'], r['p99_ms'], r['gate']])+ '</tr>'
                for name,r in report['routes'].items())
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>MQI API performance baseline</title><style>body{font:16px system-ui,sans-serif;color:#172b3a;background:#f4f7fa;margin:40px auto;max-width:1000px;padding:0 20px}h1{color:#075b64}table{border-collapse:collapse;width:100%;background:white}th,td{padding:12px;border-bottom:1px solid #d9e2e8;text-align:left}th{background:#e4eef2}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:white;padding:16px}small{color:#526577}</style>'
            '<h1>MQI API performance baseline</h1><p>'+esc(report['generated_at'])+'</p><h2>Quality gate: '+esc(report['gate'].upper())+'</h2><p>'+
            esc(report['requests'])+' requests · '+esc(report['throughput_rps'])+' requests/sec · '+esc(report['load_elapsed_seconds'])+' seconds</p>'
            '<table><thead><tr>'+''.join('<th>'+esc(h)+'</th>' for h in headings)+'</tr></thead><tbody>'+rows+'</tbody></table>'
            '<h2>Configuration and diagnostics</h2><pre>'+esc(json.dumps({k:v for k,v in report.items() if k!='limitations'},indent=2))+'</pre><h2>Limitations</h2><ul>'+
            ''.join('<li>'+esc(x)+'</li>' for x in report['limitations'])+'</ul></html>')


def publish(report, output_root):
    root = Path(output_root).expanduser()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder = root / stamp
    folder.mkdir(mode=0o700)
    for name, content in [('performance.json', json.dumps(report, indent=2)+'\n'), ('performance.html', render(report))]:
        fd = os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(content)
    return folder


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--port', type=int, default=8080)
    p.add_argument('--users', type=int, default=4)
    p.add_argument('--rounds', type=int, default=15)
    p.add_argument('--pause', type=float, default=.25)
    p.add_argument('--duration', type=float, default=120)
    p.add_argument('--p95-ms', type=float, default=500)
    p.add_argument('--error-percent', type=float, default=0)
    p.add_argument('--min-samples', type=int, default=20)
    p.add_argument('--output', default=str(Path.home()/'Library/Logs/mobile-quality/performance'))
    args = p.parse_args()
    if not sys.stdin.isatty():
        p.error('Run in an interactive terminal for secure credential entry')
    username = input('MQI username (prefer quality-viewer): ').strip() or 'quality-viewer'
    password = getpass.getpass('MQI password: ')
    try:
        report = run(args.port, username, password, args.users, args.rounds, args.pause,
                     args.duration, args.p95_ms, args.error_percent, args.min_samples)
        folder = publish(report, args.output)
    except ValueError as exc:
        p.error(str(exc))
    finally:
        del password
    print(json.dumps(report, indent=2))
    print('Reports:', folder)
    return 0 if report['gate']=='pass' else 1


if __name__ == '__main__':
    raise SystemExit(main())
