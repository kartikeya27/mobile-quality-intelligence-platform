import argparse
import json
from pathlib import Path
from backend.models import Execution
from backend.artifacts import parse_artifact
from backend.store import make_engine, metadata, persist

def main():
    parser = argparse.ArgumentParser(description='Import canonical mobile CI results into the configured database')
    sub = parser.add_subparsers(dest='command', required=True)
    seed = sub.add_parser('seed'); seed.add_argument('file', type=Path)
    artifact = sub.add_parser('artifact'); artifact.add_argument('file', type=Path)
    for key in ('repository','run-id','environment','artifact-id'):
        artifact.add_argument('--'+key, required=True)
    args = parser.parse_args()
    engine = make_engine(); metadata.create_all(engine)
    if args.command == 'seed':
        entries = [Execution.model_validate(x) for x in json.loads(args.file.read_text())]
    else:
        entries = [parse_artifact(args.file, args.repository, args.run_id, args.environment, args.artifact_id)]
    print(json.dumps({'inserted': sum(persist(engine, x) for x in entries), 'records': len(entries)}))

if __name__ == '__main__':
    main()
