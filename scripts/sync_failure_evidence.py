"""Host-side bounded collection of missing classified evidence; no LLM required."""
import argparse
import json
from pathlib import Path
import subprocess
from backend.models import Execution
from scripts.failure_evidence import collect

ROOT = Path(__file__).resolve().parents[1]


def api_command(module, *args, payload=None):
    # Run the existing DB-backed operator commands in the API image. Never export DB credentials.
    command = ['docker', 'compose', 'run', '--rm', '--no-deps', '-T', 'api',
               'python', '-m', module, *args]
    result = subprocess.run(command, cwd=ROOT, input=json.dumps(payload) if payload is not None else '',
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=120, check=True)
    return json.loads(result.stdout)


def persist(report):
    return api_command('scripts.store_failure_evidence', 'import', '/dev/stdin', payload=report)


def sync(batch, collector=collect, importer=persist):
    records = batch['records']
    total = batch['pending']
    if type(total) is not int or not isinstance(records, list) or not 0 <= len(records) <= min(total, 20):
        raise ValueError('Invalid pending batch')
    records = [Execution.model_validate(row).model_dump() for row in records]
    keys = ('repository', 'run_id', 'environment', 'artifact_id')
    if any(not r['failed'] for r in records) or len({tuple(r[k] for k in keys[:3]) for r in records}) != len(records):
        raise ValueError('Invalid candidate identity')
    result = {'pending_at_start': total, 'selected': len(records), 'inserted': 0, 'unchanged': 0,
              'deferred_by_limit': total-len(records), 'errors': []}
    for row in records:
        identity = {k: row[k] for k in keys}
        stage = 'collect'
        try:
            report = collector([row])
            if report['errors']:
                # Do not relay arbitrary remote text or exception messages.
                result['errors'].append({**identity, 'stage': stage, 'error': 'EvidenceUnavailableOrInvalid'})
                continue
            items = report['evidence']
            if len(items) != 1 or any(items[0][k] != row[k] for k in keys):
                raise ValueError('Evidence identity mismatch')
            stage = 'persist'
            saved = importer(report)
            if saved.get('records') != 1 or type(saved.get('inserted')) is not int or saved['inserted'] not in (0, 1):
                raise ValueError('Invalid import result')
            result['inserted'] += saved['inserted']
            result['unchanged'] += 1-saved['inserted']
        except Exception as exc:
            result['errors'].append({**identity, 'stage': stage, 'error': type(exc).__name__})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, choices=range(1,21), default=10)
    args = parser.parse_args()
    try:
        batch = api_command('scripts.pending_failure_evidence', '--limit', str(args.limit))
        result = sync(batch)
    except Exception as exc:
        print(json.dumps({'status':'failed', 'error':type(exc).__name__}))
        return 1
    print(json.dumps(result, indent=2))
    return 1 if result['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
