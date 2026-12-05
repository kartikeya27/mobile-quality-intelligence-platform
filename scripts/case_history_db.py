"""Database-side case history operator commands."""
import argparse, json, os, sys
from backend.store import make_engine
from backend.test_history import migrate,pending,save,assess

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['migrate','pending','import','report'])
    p.add_argument('--limit',type=int,choices=range(1,21),default=10)
    a=p.parse_args()
    if not os.environ.get('DATABASE_URL'):
        p.error('Run in API container with DATABASE_URL')
    e=make_engine()
    try:
        if a.action=='migrate':
            migrate(e); result={'status':'ok'}
        elif a.action=='pending': result=pending(e,a.limit)
        elif a.action=='import':
            raw=sys.stdin.read(3000001)
            if len(raw)>3000000: raise ValueError('Input too large')
            result=save(e,json.loads(raw))
        else: result=assess(e)
        print(json.dumps(result,indent=2))
    finally: e.dispose()

if __name__=='__main__': main()
