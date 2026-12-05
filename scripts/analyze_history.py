"""Optional local Ollama advice using only validated aggregate execution counts."""
import argparse
import json
from pathlib import Path
import re
import urllib.request
from backend.models import Execution
from backend.trends import summarize_runs, latest_complete, assess

MAX_BYTES = 1_000_000

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Redirects are not allowed')

def request_model(model, evidence):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}', model):
        raise ValueError('Invalid local model name')
    failed = sorted({
        e['repository'] for e in evidence if e['failed']
    })

    schema = {
        'type': 'object',
        'properties': {
            'suggestions': {
                'type': 'array',
                'minItems': 1,
                'maxItems': len(failed),
                'items': {
                    'type': 'object',
                    'properties': {
                        'repository': {
                            'type': 'string',
                            'enum': failed
                        },
                        'next_check': {
                            'type': 'string',
                            'minLength': 1,
                            'maxLength': 500
                        }
                    },
                    'required': ['repository', 'next_check'],
                    'additionalProperties': False
                }
            }
        },
        'required': ['suggestions'],
        'additionalProperties': False
    }

    body = {'model':model, 'stream':False, 'format':schema,
            'options':{'temperature':0,'num_predict':800},
            'system':('You are a mobile quality analyst. Aggregate counts cannot establish root causes. '
                      'Return JSON containing suggestions, a list of objects with repository and next_check. '
                      'Use only repositories with failed tests. Offer tentative investigation steps, not commands, '
                      'exact causes, or instructions to disable checks. Do not ask for credentials.'),
            'prompt': 'Return JSON matching this schema: ' + json.dumps(schema) + '\nExecution counts: ' + json.dumps(evidence,sort_keys=True)}
    req=urllib.request.Request('http://127.0.0.1:11434/api/generate',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'},method='POST')
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with opener.open(req,timeout=180) as response:
        raw=response.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES: raise ValueError('Model response too large')
    return json.loads(json.loads(raw)['response'])

def analyze(records, model=None, request=request_model):
    validated={}
    for item in records:
        record=Execution.model_validate(item).model_dump()
        key=tuple(record[k] for k in ('repository','run_id','environment'))
        if key in validated and validated[key]!=record: raise ValueError('Conflicting execution identity')
        validated[key]=record
    points=summarize_runs(validated.values())
    evidence=[{k:p[k] for k in ('repository','passed','failed','skipped')} for p in latest_complete(points)]
    result={'source':'deterministic','assessment':assess(points),'limitations':'Latest complete imported device matrices only; aggregate counts cannot establish root cause. Model suggestions are unverified.'}
    failed={e['repository'] for e in evidence if e['failed']}
    if model and failed:
        try:
            response=request(model,evidence)
            suggestions=response['suggestions']
            if not isinstance(suggestions,list) or not 1<=len(suggestions)<=len(failed): raise ValueError('Invalid suggestions')
            seen=set(); clean=[]
            for suggestion in suggestions:
                repo=suggestion['repository']; text=suggestion['next_check']
                if repo not in failed or repo in seen or not isinstance(text,str) or not text.strip() or len(text)>500: raise ValueError('Invalid model output')
                seen.add(repo); clean.append({'repository':repo,'next_check':text.strip()})
            result.update(source='deterministic_with_local_model',model_suggestions=clean)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result.update(model_status='unavailable_or_invalid',model_error_type=type(exc).__name__)
    elif model:
        result['model_status']='not_needed_no_failures_in_complete_matrices'
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('history',type=Path);p.add_argument('--model');p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    with a.history.open('rb') as f: raw=f.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES: raise ValueError('History input too large')
    result=analyze(json.loads(raw),a.model)
    a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(result,indent=2)+'\n')

if __name__=='__main__': main()
