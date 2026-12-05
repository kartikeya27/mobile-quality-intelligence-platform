"""Explicit read-only GitHub artifact sync. Requires authenticated GitHub CLI on the host."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.request
import urllib.error
from backend.artifacts import parse_artifact

OWNER = 'kartikeya27'
WORKFLOWS = {
    'Android-framework': ('modern-mobile-quality.yml', {'android-device-evidence-api-34': 'api34', 'android-device-evidence-api-35': 'api35'}),
    'iOS-framework': ('modern-mobile-quality.yml', {'ios-device-evidence-iphone16': 'iphone16', 'ios-device-evidence-iphone16pro': 'iphone16pro'}),
    'EspressoFramework': ('modern-native-quality.yml', {'instrumentation-results-api-34': 'api34', 'instrumentation-results-api-35': 'api35'}),
}
MAX_ARCHIVE = 50 * 1024 * 1024

def gh_json(args):
    from scripts.github_retry import retry_read

    def operation():
        return subprocess.check_output(
            ['gh', *args],
            stderr=subprocess.PIPE,
            timeout=90
        )

    return json.loads(retry_read(operation))

def download(repo, artifact, dest):
    import tempfile
    from pathlib import Path
    from scripts.github_retry import retry_read

    dest = Path(dest)

    def operation():
        temporary = None

        try:
            with tempfile.NamedTemporaryFile(
                mode='wb',
                prefix='.artifact-',
                suffix='.tmp',
                dir=dest.parent,
                delete=False
            ) as f:
                temporary = Path(f.name)

                subprocess.run(
                    [
                        'gh', 'api',
                        f'repos/{OWNER}/{repo}/actions/artifacts/{artifact}/zip'
                    ],
                    stdout=f,
                    stderr=subprocess.PIPE,
                    check=True,
                    timeout=120
                )

            size = temporary.stat().st_size

            if size == 0:
                raise ValueError('Artifact archive is empty')

            if size > MAX_ARCHIVE:
                raise ValueError('Artifact archive exceeds size limit')

            temporary.replace(dest)

        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    retry_read(operation)

def espresso_blocked(run_id, get_json):
    try:
        pages = get_json([
            'api',
            f'repos/{OWNER}/EspressoFramework/actions/runs/{run_id}/jobs?per_page=100',
            '--paginate', '--slurp'
        ])
        jobs = [job for page in pages for job in page['jobs']]
        build_failed = any(
            j['name'] == 'build' and j['conclusion'] == 'failure'
            for j in jobs
        )
        emulators = [
            j for j in jobs
            if j['name'] == 'emulator'
            or j['name'].startswith('emulator (')
        ]
        names = {j['name'] for j in emulators}
        complete = (
            'emulator' in names
            or {'emulator (34)', 'emulator (35)'} <= names
        )
        return build_failed and complete and all(
            j['conclusion'] == 'skipped' for j in emulators
        )
    except (OSError, subprocess.SubprocessError, ValueError,
            KeyError, TypeError, AttributeError):
        return False


def collect(limit=5, repositories=None, get_json=gh_json,
            fetch=download, *, notices=None):
    notices = [] if notices is None else notices
    records, errors = [], []
    for repo in repositories or WORKFLOWS:
        workflow, names = WORKFLOWS[repo]
        try:
            runs = get_json(['run', 'list', '-R', f'{OWNER}/{repo}', '--workflow', workflow,
                             '--status', 'completed', '--limit', str(limit), '--json', 'databaseId,conclusion,event'])
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            errors.append({'repository': repo, 'error': type(e).__name__}); continue
        for run in runs:
            if run.get('conclusion') not in ('success', 'failure') or run.get('event') not in ('pull_request', 'workflow_dispatch'):
                continue
            run_id = str(run['databaseId'])
            if not run_id.isdecimal():
                errors.append({'repository': repo, 'error': 'InvalidRunId'}); continue
            try:
                pages = get_json(['api', f'repos/{OWNER}/{repo}/actions/runs/{run_id}/artifacts?per_page=100', '--paginate', '--slurp'])
                artifacts = [a for page in pages for a in page['artifacts']]
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as e:
                errors.append({'repository': repo, 'run_id': run_id, 'error': type(e).__name__}); continue
            blocked = None
            for name, env in names.items():
                matches = [a for a in artifacts if a.get('name') == name and not a.get('expired')]
                if len(matches) != 1:
                    if (repo == 'EspressoFramework'
                            and run['conclusion'] == 'failure'
                            and not any(a.get('name') == name for a in artifacts)):
                        if blocked is None:
                            blocked = espresso_blocked(run_id, get_json)
                        if blocked:
                            notices.append({
                                'repository': repo,
                                'run_id': run_id,
                                'environment': env,
                                'status': 'NotExecutedUpstreamBuildFailure'
                            })
                            continue
                    errors.append({'repository': repo, 'run_id': run_id, 'environment': env, 'error': 'MissingOrAmbiguousArtifact'}); continue
                artifact = matches[0]
                aid = str(artifact.get('id', ''))
                size = artifact.get('size_in_bytes')
                if not aid.isdecimal() or type(size) is not int or not 0 < size <= MAX_ARCHIVE:
                    errors.append({'repository': repo, 'run_id': run_id, 'environment': env, 'error': 'InvalidArtifactMetadata'}); continue
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        dest = Path(tmp) / 'artifact.zip'
                        fetch(repo, aid, dest)
                        records.append(parse_artifact(dest, repo, run_id, env, aid).model_dump())
                except Exception as e:
                    # Report only exception type, not remote content or credentials.
                    errors.append({'repository': repo, 'run_id': run_id, 'environment': env, 'error': type(e).__name__})
    return records, errors

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Ingestion redirects are not allowed')

def publish(records, token):
    if not token:
        raise ValueError('Set INGEST_TOKEN before publishing')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    counts = {'inserted': 0, 'unchanged': 0, 'conflicts': 0}
    for record in records:
        req = urllib.request.Request('http://127.0.0.1:8000/api/executions', data=json.dumps(record).encode(),
                headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token}, method='POST')
        try:
            with opener.open(req, timeout=20) as response:
                counts['inserted' if response.status == 201 else 'unchanged'] += 1
        except urllib.error.HTTPError as e:
            if e.code != 409: raise
            counts['conflicts'] += 1
    return counts

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=int, default=5, choices=range(1, 21), metavar='1..20')
    parser.add_argument('--repository', action='append', choices=WORKFLOWS)
    parser.add_argument('--output', type=Path, default=Path('data/synced-ci.json'))
    parser.add_argument('--publish', action='store_true', help='Publish to local API using INGEST_TOKEN')
    args = parser.parse_args()
    notices = []
    records, errors = collect(
        args.limit, args.repository, notices=notices
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(records, indent=2) + '\n')
    outcome = {
        'records': len(records),
        'errors': errors,
        'notices': notices,
        'output': str(args.output)
    }
    if args.publish:
        outcome.update(publish(records, os.getenv('INGEST_TOKEN', '')))
    print(json.dumps(outcome, indent=2))
    raise SystemExit(1 if errors or not records or outcome.get('conflicts') else 0)

if __name__ == '__main__':
    main()
