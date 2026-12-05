"""Collect bounded JUnit test-case history from GitHub, using the existing verified artifact rules."""
import argparse, hashlib, json, tempfile
from collections import Counter
from pathlib import Path, PurePosixPath
from zipfile import ZipFile
from defusedxml.ElementTree import fromstring
from backend.models import Execution
from scripts.failure_evidence import classify, MAX_XML, MAX_ARCHIVE, OWNER, WORKFLOWS, gh_json, download
from scripts.sync_failure_evidence import api_command


def parse(path):
    if path.stat().st_size>MAX_ARCHIVE: raise ValueError('Archive too large')
    cases=[]; seen=set()
    with ZipFile(path) as archive:
        entries=[x for x in archive.infolist() if not x.is_dir() and PurePosixPath(x.filename).name.startswith('TEST-') and x.filename.endswith('.xml')]
        if len(entries)>500 or len({x.filename for x in entries})!=len(entries): raise ValueError('Invalid inventory')
        aggregate={PurePosixPath(x.filename).parent for x in entries if PurePosixPath(x.filename).name=='TEST-TestSuite.xml'}
        entries=[x for x in entries if not any(PurePosixPath(x.filename).is_relative_to(p/'junitreports') for p in aggregate)]
        if not entries or sum(x.file_size for x in entries)>MAX_XML*5: raise ValueError('Invalid XML inventory')
        for entry in entries:
            if entry.file_size>MAX_XML: raise ValueError('XML too large')
            with archive.open(entry) as f: raw=f.read(MAX_XML+1)
            if len(raw)>MAX_XML: raise ValueError('XML too large')
            for case in fromstring(raw).iter('testcase'):
                cls,name=case.get('classname'),case.get('name')
                if not cls or not name or len(cls)+len(name)>4096: raise ValueError('Missing or invalid test identity')
                ident=hashlib.sha256(json.dumps([cls,name],ensure_ascii=True,separators=(',',':')).encode()).hexdigest()
                if ident in seen or len(cases)>=10000: raise ValueError('Ambiguous identity or too many cases')
                seen.add(ident)
                error=case.find('failure')
                if error is None: error=case.find('error')
                outcome='failed' if error is not None else 'skipped' if case.find('skipped') is not None else 'passed'
                cases.append({'test_id':ident,'outcome':outcome,'category':classify(error) if error is not None else 'none'})
    return cases,len(entries)


def collect(row,get_json=gh_json,fetch=download):
    r=Execution.model_validate(row).model_dump()
    repo,run,env,aid=(r[k] for k in ('repository','run_id','environment','artifact_id'))
    names=[n for n,v in WORKFLOWS[repo][1].items() if v==env]
    if len(names)!=1: raise ValueError('Unknown environment')
    pages=get_json(['api',f'repos/{OWNER}/{repo}/actions/runs/{run}/artifacts?per_page=100','--paginate','--slurp'])
    matches=[a for p in pages for a in p['artifacts'] if a.get('name')==names[0] and not a.get('expired')]
    if len(matches)!=1 or str(matches[0].get('id'))!=aid: raise ValueError('Artifact identity mismatch')
    size=matches[0].get('size_in_bytes')
    if type(size) is not int or not 0<size<=MAX_ARCHIVE: raise ValueError('Invalid archive size')
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'artifact.zip'; fetch(repo,aid,path); cases,n=parse(path)
    counts=Counter(x['outcome'] for x in cases)
    if n!=r['report_files'] or any(counts[k]!=r[k] for k in ('passed','failed','skipped')): raise ValueError('Count mismatch')
    return {'execution':r,'cases':cases}


def sync(batch,collector=collect,importer=lambda r:api_command('scripts.case_history_db','import',payload=r)):
    rows=batch['records']; result={'pending_at_start':batch['pending'],'selected':len(rows),'inserted_cases':0,'errors':[]}
    for r in rows:
        try:
            saved=importer(collector(r)); result['inserted_cases']+=saved['inserted']
        except Exception as exc:
            result['errors'].append({k:r[k] for k in ('repository','run_id','environment','artifact_id')}|{'error':type(exc).__name__})
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--limit',type=int,choices=range(1,21),default=10); a=p.parse_args()
    result=sync(api_command('scripts.case_history_db','pending','--limit',str(a.limit)))
    print(json.dumps(result,indent=2)); return int(bool(result['errors']))

if __name__=='__main__': raise SystemExit(main())
