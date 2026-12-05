"""Bounded local-model advice from classified, persisted evidence only."""
import http.client
import json
from threading import Lock
from time import monotonic
from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from .auth import audit
from .evidence_store import evidence, identity, normalize
from .models import Repository

MODEL = 'qwen2.5:3b'
CHECKS = {
    'session_creation': 'Inspect Appium session creation and driver logs on the same device configuration.',
    'simulator_boot': 'Verify simulator boot completion and readiness before opening sessions.',
    'webdriveragent_startup': 'Inspect WebDriverAgent startup and Xcode diagnostics; verify the status endpoint.',
    'synchronization_or_locator': 'Review element locators, waits and synchronization under the same configuration.',
    'assertion': 'Compare the expected and observed behavior; reproduce on the same build and device.',
    'unclassified': 'Review the original test evidence and classify the exception before attributing cause.',
}

class Investigation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    repository: Repository
    run_id: str = Field(pattern=r'^\d{1,20}$')
    environment: str = Field(pattern=r'^[A-Za-z0-9_-]{1,60}$')
    artifact_id: str = Field(pattern=r'^\d{1,20}$')


def model_order(categories):
    # Fixed destination; never accept model, prompt, URL, logs or credentials from clients.
    # Direct HTTP connection does not follow redirects or use environment proxies.
    keys = sorted(categories)
    schema = {'type':'object','properties':{'order':{'type':'array',
        'items':{'type':'string','enum':keys},'minItems':len(keys),'maxItems':len(keys)}},
        'required':['order'],'additionalProperties':False}
    payload = {'model':MODEL,'stream':False,'format':schema,
        'system':'Rank the observed mobile test failure signatures in investigation order. Return each category exactly once. Do not infer a root cause.',
        'prompt':json.dumps({'observed_counts':categories,'allowed_checks':{k:CHECKS[k] for k in keys},'schema':schema},sort_keys=True),
        'options':{'temperature':0,'num_predict':160,'num_ctx':2048}}
    conn = http.client.HTTPConnection('host.docker.internal',11434,timeout=45)
    try:
        conn.request('POST','/api/generate',body=json.dumps(payload),headers={'Content-Type':'application/json'})
        response=conn.getresponse()
        if response.status!=200: raise ValueError('Model unavailable')
        raw=response.read(65537)
        if len(raw)>65536: raise ValueError('Model response too large')
        envelope=json.loads(raw)
        if not isinstance(envelope,dict) or envelope.get('done') is not True: raise ValueError('Incomplete model response')
        obj=json.loads(envelope['response'])
        if not isinstance(obj,dict) or set(obj)!={'order'}: raise ValueError('Invalid model response')
        order=obj['order']
        if not isinstance(order,list) or any(not isinstance(k,str) for k in order) or len(order)!=len(keys) or set(order)!=set(keys):
            raise ValueError('Invalid model categories')
        return order
    finally:
        conn.close()


def install_ai_investigation(app, engine, read_access, required):
    gate=Lock()
    last_finished=float('-inf')

    @app.post('/api/intelligence/investigate')
    def investigate(body: Investigation, response: Response, user=Depends(read_access)):
        nonlocal last_finished
        if not required: raise HTTPException(503,'AI investigation requires enforced authentication')
        if user['role'] not in ('admin','engineer'): raise HTTPException(403,'Forbidden')
        response.headers['Cache-Control']='no-store'
        if not gate.acquire(blocking=False):
            raise HTTPException(429,'An investigation is already running',headers={'Retry-After':'15','Cache-Control':'no-store'})
        started=False
        try:
            remaining=15-(monotonic()-last_finished)
            if remaining>0: raise HTTPException(429,'Investigation cooldown',headers={'Retry-After':str(max(1,int(remaining)+1)),'Cache-Control':'no-store'})
            target=body.model_dump()
            with engine.begin() as c:
                row=c.execute(select(evidence).where(identity(evidence,target),evidence.c.artifact_id==body.artifact_id)).mappings().one_or_none()
                if row is None: raise HTTPException(404,'Stored failure evidence not found')
                try:
                    valid=normalize({**dict(row),'counts':{k:row[k] for k in ('passed','failed','skipped')}})
                except (ValueError,KeyError,TypeError) as exc:
                    raise HTTPException(503,'Stored evidence invalid') from exc
                audit(c,user['id'],'ai.investigation_requested',body.artifact_id)
            started=True
            cats=valid['classifications']
            order=sorted(cats,key=lambda k:(-cats[k],k))
            status='deterministic_fallback'
            try:
                order=model_order(cats)
                # Validate again at the boundary before using any model result.
                if not isinstance(order,list) or any(not isinstance(k,str) for k in order) or len(order)!=len(cats) or set(order)!=set(cats):
                    raise ValueError('Invalid ranking')
                status='accepted_unverified_advice'
            except (OSError,http.client.HTTPException,ValueError,KeyError,TypeError):
                order=sorted(cats,key=lambda k:(-cats[k],k))
            with engine.begin() as c:
                audit(c,user['id'],'ai.investigation_completed' if status=='accepted_unverified_advice' else 'ai.investigation_fallback',body.artifact_id)
            return {'evidence':target,'classifications':cats,'model':MODEL,'model_status':status,
                'checks':[{'category':k,'recommendation':CHECKS[k]} for k in order],
                'limitations':'Observed signatures are not confirmed root causes. Model ranking is advisory; no commands are executed.'}
        except SQLAlchemyError as exc:
            raise HTTPException(503,'Investigation evidence or audit storage unavailable') from exc
        finally:
            if started: last_finished=monotonic()
            gate.release()
