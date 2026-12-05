import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread, Lock
import pytest
from scripts.performance_check import run, percentile, summarize, ROUTES, publish, render

@pytest.fixture
def server():
    state = {'tokens': set(), 'logins': 0, 'logouts': 0, 'fail': False, 'deny': False}
    lock = Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def reply(self, status, body):
            data = json.dumps(body).encode() if status != 204 else b''
            self.send_response(status); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
        def do_POST(self):
            if self.path == '/api/auth/login':
                self.rfile.read(int(self.headers['Content-Length']))
                with lock:
                    state['logins'] += 1
                    if state['deny'] and state['logins'] == 2:
                        self.reply(429, {}); return
                    token = f"test-token-{state['logins']}"; state['tokens'].add(token)
                self.reply(200, {'access_token': token})
            elif self.path == '/api/auth/logout':
                with lock:
                    state['tokens'].discard(self.headers.get('Authorization','')[7:]); state['logouts'] += 1
                self.reply(204, None)
            else: self.reply(405, {})
        def do_GET(self):
            with lock:
                valid = self.headers.get('Authorization','')[7:] in state['tokens']
            if not valid: self.reply(401, {}); return
            if self.path == ROUTES['executions']: self.reply(200, [])
            elif self.path == ROUTES['trends']: self.reply(200, {'runs':[], 'latest_complete':{}, 'assessment':[]})
            elif self.path == ROUTES['intelligence']:
                self.reply(503 if state['fail'] else 200, {k: {} for k in ('observations','classifications','regression','risk','devices','flaky_count')})
            else: self.reply(404, {})
    s = ThreadingHTTPServer(('127.0.0.1',0), Handler)
    t = Thread(target=s.serve_forever, daemon=True); t.start()
    try: yield s.server_port, state
    finally: s.shutdown(); s.server_close(); t.join()

def test_percentiles_and_incomplete_gate():
    assert percentile([1,2,3,100], .95) == 100
    assert percentile([], .5) is None
    assert all(r['gate']=='fail' for r in summarize([], 4, 500, 0, 2).values())

def test_live_http_success_and_cleanup(server):
    port, state = server
    result = run(port, 'viewer', 'secret', users=2, rounds=2, pause=.2, min_samples=4)
    assert result['gate']=='pass' and result['requests']==12
    assert state['logins']==state['logouts']==2 and not state['tokens']
    assert 'secret' not in json.dumps(result) and 'test-token' not in json.dumps(result)

def test_http_failure_gate(server):
    port,state=server; state['fail']=True
    result=run(port,'viewer','secret',users=1,rounds=2,pause=.2,min_samples=2)
    assert result['gate']=='fail' and result['routes']['intelligence']['outcomes']=={'503':2}
    assert result['routes']['executions']['gate']=='pass' and not state['tokens']

def test_rate_limit_no_retry_and_cleanup(server):
    port,state=server; state['deny']=True
    result=run(port,'viewer','secret',users=3,rounds=1,pause=.2,min_samples=1)
    assert result['setup_error']=='login_http_429' and state['logins']==2
    assert state['logouts']==1 and not state['tokens'] and result['gate']=='fail'

def test_bounds(server):
    port,state=server
    with pytest.raises(ValueError): run(port,'viewer','secret',users=9)
    assert state['logins']==0

def test_report_escape_and_permissions(tmp_path):
    r={'generated_at':'<script>','gate':'fail','requests':0,'throughput_rps':0,'load_elapsed_seconds':0,
       'routes':summarize([],1,500,0,1),'limitations':['<script>']}
    assert '<script>' not in render(r) and '&lt;script&gt;' in render(r)
    p=publish(r,tmp_path)
    assert (p/'performance.json').stat().st_mode & 0o777 == 0o600
    assert json.loads((p/'performance.json').read_text())==r
    assert (p/'performance.html').is_file()

def test_latency_gate():
    samples=[(name, 501, '200') for name in ROUTES for _ in range(2)]
    assert all(r['reasons']==['p95_exceeded_or_unavailable'] for r in summarize(samples,2,500,0,2).values())

def test_payload_validation():
    from scripts.performance_check import valid_payload
    assert not valid_payload('intelligence', b'{"detail":"unavailable"}')
    assert not valid_payload('executions', b'{}')
    assert valid_payload('executions', b'[]')
