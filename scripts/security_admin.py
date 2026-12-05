"""Local operator-only migration and initial administrator provisioning."""
import argparse
import getpass
import json
import os
import sys
from backend.security import migrate, bootstrap_admin, status, BootstrapAlreadyCompleted
from backend.store import make_engine


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('migrate')
    commands.add_parser('status')
    bootstrap = commands.add_parser('bootstrap')
    bootstrap.add_argument('--username', required=True)
    args = parser.parse_args()
    if not os.environ.get('DATABASE_URL'):
        parser.error('DATABASE_URL must be configured explicitly')
    engine = make_engine()
    try:
        if args.command == 'migrate':
            migrate(engine)
            print(json.dumps(status(engine)))
        elif args.command == 'status':
            print(json.dumps(status(engine)))
        else:
            if not sys.stdin.isatty():
                parser.error('An interactive terminal is required for password entry')
            password = getpass.getpass('New administrator password: ')
            if password != getpass.getpass('Confirm administrator password: '):
                parser.error('Passwords do not match')
            print(json.dumps(bootstrap_admin(engine, args.username, password)))
    except (ValueError, BootstrapAlreadyCompleted) as exc:
        parser.exit(1, f'ERROR: {exc}\n')
    finally:
        engine.dispose()


if __name__ == '__main__':
    main()
