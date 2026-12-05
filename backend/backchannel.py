"""Session-scoped OIDC backchannel logout for the confidential MQI pilot.

Separate additive feature schema; no changes to existing security version 1-3.
Receipts and revoked SID tombstones are retained for the pilot (no raw tokens).
"""
import hashlib
import json
import time
from urllib.parse import parse_qsl

import jwt
from fastapi import Request, Response
from starlette.concurrency import run_in_threadpool
from sqlalchemy import (MetaData, Table, Column, String, Integer, DateTime,
                        ForeignKey, select, insert, update, text)
from sqlalchemy.exc import SQLAlchemyError
from .security import users, utcnow

EVENT = 'http://schemas.openid.net/event/backchannel-logout'
MAX_AGE = 300
MAX_BODY = 65536
metadata = MetaData()
mutex = Table('security_oidc_logout_lock', metadata, Column('id', Integer, primary_key=True))
links = Table('security_oidc_sessions', metadata,
    Column('session_id', String(36), primary_key=True),
    Column('provider_key', String(64), nullable=False, index=True),
    Column('subject_key', String(64), nullable=False))
revocations = Table('security_oidc_revocations', metadata,
    Column('provider_key', String(64), primary_key=True),
    Column('received_at', DateTime(timezone=True), nullable=False))
receipts = Table('security_oidc_logout_receipts', metadata,
    Column('receipt_key', String(64), primary_key=True),
    Column('payload_digest', String(64), nullable=False),
    Column('received_at', DateTime(timezone=True), nullable=False))


def scoped(config, kind, value):
    return hashlib.sha256(json.dumps([config.issuer, config.client_id, kind, value],
        separators=(',', ':')).encode()).hexdigest()


def opaque(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and not any(ord(c)<32 for c in value)


def lock(conn):
    # One transaction-wide lock shared by callback and logout. SQLite acquires
    # its writer lock here; PostgreSQL serializes on this single row.
    if conn.execute(update(mutex).where(mutex.c.id == 1).values(id=1)).rowcount != 1:
        raise RuntimeError('Backchannel migration missing')


def migrate(engine, sessions, audit):
    from .identity_policy import SSO_ONLY
    with engine.begin() as conn:
        if conn.dialect.name == 'postgresql':
            conn.execute(text('SELECT pg_advisory_xact_lock(741903021)'))
        metadata.create_all(conn)
        if conn.execute(select(mutex.c.id).where(mutex.c.id==1)).first() is None:
            conn.execute(insert(mutex).values(id=1))
        lock(conn)
        # Never infer a Keycloak SID from historical login events.
        old = conn.execute(update(sessions).where(
            sessions.c.user_id.in_(select(users.c.id).where(users.c.password_hash==SSO_ONLY)),
            sessions.c.revoked_at.is_(None),
            ~select(links.c.session_id).where(links.c.session_id==sessions.c.id).exists()
        ).values(revoked_at=utcnow()).returning(sessions.c.id,sessions.c.user_id)).all()
        for sid, uid in old:
            audit(conn,uid,'auth.oidc_unmapped_revoked',sid)


def record_login(conn, config, claims, session_id):
    # Caller acquired the lock before reading/writing session/user records.
    key = scoped(config,'sid',claims['sid'])
    subject = scoped(config,'sub',claims['sub'])
    if conn.execute(select(revocations.c.provider_key).where(revocations.c.provider_key==key)).first():
        raise ValueError('Provider session already revoked')
    existing = conn.execute(select(links.c.subject_key).where(links.c.provider_key==key).distinct()).scalars().all()
    if any(x != subject for x in existing):
        raise ValueError('Provider SID subject mismatch')
    conn.execute(insert(links).values(session_id=session_id,provider_key=key,subject_key=subject))


def verify_logout_token(token, config):
    from .oidc import verified_claims
    claims = verified_claims(token,config,['iss','aud','iat','exp','jti','events','sid'])
    now = int(time.time())
    if type(claims['iat']) is not int or type(claims['exp']) is not int or not now-MAX_AGE <= claims['iat'] <= now or claims['exp'] <= claims['iat']:
        raise ValueError('Invalid logout token time')
    if 'nonce' in claims or not opaque(claims['sid']) or not opaque(claims['jti']) or ('sub' in claims and not opaque(claims['sub'])):
        raise ValueError('Invalid logout token identity')
    events = claims['events']
    if not isinstance(events,dict) or not isinstance(events.get(EVENT),dict):
        raise ValueError('Invalid logout event')
    return claims


def revoke(engine, config, claims, sessions, audit):
    key = scoped(config,'sid',claims['sid'])
    receipt = scoped(config,'jti',claims['jti'])
    payload = hashlib.sha256(json.dumps(claims,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    with engine.begin() as conn:
        lock(conn)
        previous = conn.execute(select(receipts.c.payload_digest).where(receipts.c.receipt_key==receipt)).scalar_one_or_none()
        if previous is not None:
            if previous != payload:
                raise ValueError('Conflicting logout token identifier')
            return  # identical retry is idempotent, including after restart
        if 'sub' in claims:
            subject = scoped(config,'sub',claims['sub'])
            subjects = conn.execute(select(links.c.subject_key).where(links.c.provider_key==key).distinct()).scalars().all()
            if any(x != subject for x in subjects):
                raise ValueError('Logout subject mismatch')
        if conn.execute(select(revocations.c.provider_key).where(revocations.c.provider_key==key)).first() is None:
            conn.execute(insert(revocations).values(provider_key=key,received_at=utcnow()))
        conn.execute(insert(receipts).values(receipt_key=receipt,payload_digest=payload,received_at=utcnow()))
        rows = conn.execute(update(sessions).where(sessions.c.revoked_at.is_(None),
            sessions.c.id.in_(select(links.c.session_id).where(links.c.provider_key==key))
        ).values(revoked_at=utcnow()).returning(sessions.c.id,sessions.c.user_id)).all()
        for sid, uid in rows:
            # actor_id is the affected account, not an assertion about the IdP administrator.
            audit(conn,uid,'auth.oidc_backchannel_logout',sid)


def install(router, engine, config, sessions, audit):
    @router.post('/oidc/backchannel-logout', include_in_schema=False)
    async def backchannel(request: Request):
        def reply(status):
            return Response(status_code=status,headers={'Cache-Control':'no-store'})
        if request.headers.get('content-type','').split(';',1)[0].strip().lower() != 'application/x-www-form-urlencoded':
            return reply(400)
        try:
            body = bytearray()
            async for chunk in request.stream():
                if len(body)+len(chunk)>MAX_BODY:
                    return reply(400)
                body.extend(chunk)
            pairs = parse_qsl(body.decode('ascii'),keep_blank_values=True,strict_parsing=True,max_num_fields=16,errors='strict')
            tokens = [v for k,v in pairs if k=='logout_token']
            if len(tokens)!=1:
                return reply(400)
            claims = await run_in_threadpool(verify_logout_token,tokens[0],config)
            await run_in_threadpool(revoke,engine,config,claims,sessions,audit)
        except (ValueError, jwt.PyJWTError, KeyError, TypeError):
            return reply(400)
        except (OSError, SQLAlchemyError):
            # No raw token or provider response in logs or HTTP error body.
            return reply(503)
        return reply(200)
