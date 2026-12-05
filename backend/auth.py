"""Local JWT authentication with persisted, revocable sessions."""
import hashlib
import secrets
from datetime import timedelta
from uuid import uuid4
import jwt
from fastapi import APIRouter, HTTPException, Request, Response, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy import MetaData, Table, Column, String, DateTime, ForeignKey, select, insert, update, text
from .login_limits import admit_login
from .identity_policy import configured_links, enroll, sso_managed, SSO_ONLY
from .security import users, audit_events, versions, normalize_username, verify_password, hash_password, utcnow, allowed

# Separate session metadata; reference the existing user ID column directly.
metadata = MetaData()
sessions = Table('security_sessions', metadata,
    Column('id', String(36), primary_key=True),
    Column('user_id', String(36), ForeignKey(users.c.id), nullable=False, index=True),
    Column('refresh_digest', String(64), nullable=False, unique=True),
    Column('expires_at', DateTime(timezone=True), nullable=False),
    Column('revoked_at', DateTime(timezone=True)),
    Column('created_at', DateTime(timezone=True), nullable=False))
ACCESS_SECONDS = 900
REFRESH_SECONDS = 7 * 86400
ISSUER = 'mobile-quality-intelligence'
AUDIENCE = 'mqi-api'
COOKIE = 'mqi_stage_refresh'

def migrate_sessions(engine):
    with engine.begin() as conn:
        if engine.dialect.name == 'postgresql':
            conn.execute(text('SELECT pg_advisory_xact_lock(741903021)'))
        applied = set(conn.execute(select(versions.c.version)).scalars())
        if 1 not in applied or applied - {1, 2, 3}:
            raise RuntimeError('Security foundation version 1 required')
        sessions.create(conn, checkfirst=True)
        if 2 not in applied:
            conn.execute(insert(versions).values(version=2, applied_at=utcnow()))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def audit(conn, uid, action, target):
    conn.execute(insert(audit_events).values(id=str(uuid4()), actor_id=uid,
        action=action, target_id=target, created_at=utcnow()))


def identity(row):
    return {'id': row['id'], 'username': row['username'], 'role': row['role'],
            'sso_managed': sso_managed(row)}


class Login(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


def install_auth(app, engine, key, required=False, secure_cookie=False):
    from .oidc import Settings, install_oidc, logout_url
    links = configured_links()
    oidc = Settings.load(secure_cookie)
    if (oidc is not None or links) and (not key or not required):
        raise RuntimeError('OIDC pilot requires MQI_JWT_SECRET and enforced user authentication')
    if not key:
        if required:
            raise RuntimeError('Authentication enforcement requires MQI_JWT_SECRET')
        return lambda: None
    if len(key.encode()) < 32:
        raise RuntimeError('MQI_JWT_SECRET must have at least 32 bytes')
    enroll(engine, links, sessions, audit)
    from . import backchannel
    backchannel.migrate(engine, sessions, audit)
    # Refuse pre-MFA SSO sessions on upgrade; local recovery sessions are retained.
    with engine.begin() as conn:
        proof = select(audit_events.c.id).where(
            audit_events.c.actor_id == sessions.c.user_id,
            audit_events.c.target_id == sessions.c.id,
            audit_events.c.action == 'auth.oidc_mfa').exists()
        conn.execute(update(sessions).where(
            sessions.c.user_id.in_(select(users.c.id).where(users.c.password_hash == SSO_ONLY)),
            sessions.c.revoked_at.is_(None), ~proof).values(revoked_at=utcnow()))
    router = APIRouter(prefix='/api/auth', tags=['authentication'])
    # Equal-cost verification for unknown accounts; no username existence disclosure.
    dummy = hash_password(secrets.token_urlsafe(32))

    def reject():
        return HTTPException(401, 'Invalid credentials or session', headers={'WWW-Authenticate':'Bearer'})

    def access(row, sid):
        now = utcnow()
        return jwt.encode({'sub': row['id'], 'sid': sid, 'iat': now,
            'exp': now + timedelta(seconds=ACCESS_SECONDS), 'iss': ISSUER,
            'aud': AUDIENCE, 'jti': str(uuid4())}, key, algorithm='HS256')

    def result(response, row, sid, refresh, max_age=REFRESH_SECONDS):
        response.headers['Cache-Control'] = 'no-store'
        response.set_cookie(COOKIE, refresh, max_age=max_age, httponly=True,
                            secure=secure_cookie, samesite='strict', path='/api/auth')
        return {'access_token': access(row, sid), 'token_type': 'bearer',
                'expires_in': ACCESS_SECONDS, 'user': identity(row)}

    def create_oidc_session(response, uid, lifetime, verified):
        # Only explicitly linked, active non-admin local identities may use the pilot.
        sid, refresh = str(uuid4()), secrets.token_urlsafe(48)
        now = utcnow()
        with engine.begin() as conn:
            backchannel.lock(conn)
            row = conn.execute(select(users).where(users.c.id == uid).with_for_update()).mappings().one_or_none()
            if not row or not row['active'] or row['role'] not in ('engineer','viewer') or not sso_managed(row):
                raise reject()
            conn.execute(insert(sessions).values(id=sid, user_id=uid, refresh_digest=digest(refresh),
                expires_at=now+timedelta(seconds=lifetime), created_at=now))
            backchannel.record_login(conn, oidc, verified, sid)
            audit(conn, uid, 'auth.oidc_login', sid)
            audit(conn, uid, 'auth.oidc_mfa', sid)
        # Reuse existing refresh cookie and revocation machinery. No IdP tokens stored.
        result(response, row, sid, refresh, lifetime)

    install_oidc(router, oidc, key, create_oidc_session)
    if oidc is not None:
        backchannel.install(router, engine, oidc, sessions, audit)

    def principal(authorization: str | None = Header(None)):
        if not authorization or not authorization.startswith('Bearer '):
            raise reject()
        try:
            claims = jwt.decode(authorization[7:], key, algorithms=['HS256'],
                audience=AUDIENCE, issuer=ISSUER,
                options={'require':['sub','sid','iat','exp','iss','aud','jti']})
        except jwt.PyJWTError:
            raise reject()
        with engine.connect() as conn:
            row = conn.execute(select(users).join(sessions, sessions.c.user_id==users.c.id).where(
                users.c.id==claims['sub'], users.c.active.is_(True),
                sessions.c.id==claims['sid'], sessions.c.revoked_at.is_(None),
                sessions.c.expires_at>utcnow())).mappings().one_or_none()
        if row is None:
            raise reject()
        return {**identity(row), 'sid': claims['sid']}

    def read_permission(user=Depends(principal)):
        if not allowed(user['role'], 'quality:read'):
            raise HTTPException(403, 'Forbidden')
        return user

    @router.post('/login')
    def login(body: Login, response: Response):
        try:
            username = normalize_username(body.username)
        except ValueError:
            username = ''
        retry = admit_login(engine, username, key)
        if retry:
            raise HTTPException(429, 'Too many sign-in attempts. Try again later.',
                                headers={'Retry-After': str(retry), 'Cache-Control': 'no-store'})
        with engine.connect() as conn:
            row = conn.execute(select(users).where(users.c.username==username)).mappings().one_or_none()
        valid = verify_password(row['password_hash'] if row and not sso_managed(row) else dummy, body.password)
        if row is None or sso_managed(row) or not valid or not row['active']:
            if row is not None:
                with engine.begin() as conn:
                    audit(conn, row['id'], 'auth.login_failed', row['id'])
            raise reject()
        sid, refresh = str(uuid4()), secrets.token_urlsafe(48)
        now = utcnow()
        with engine.begin() as conn:
            # Serialize session creation with password changes, resets and deactivation.
            fresh = conn.execute(select(users).where(users.c.id == row['id']).with_for_update()).mappings().one_or_none()
            if not fresh or not fresh['active'] or sso_managed(fresh) or fresh['password_hash'] != row['password_hash']:
                raise reject()
            row = fresh
            conn.execute(insert(sessions).values(id=sid,user_id=row['id'],refresh_digest=digest(refresh),
                expires_at=now+timedelta(seconds=REFRESH_SECONDS),created_at=now))
            audit(conn,row['id'],'auth.login',sid)
        return result(response,row,sid,refresh)

    @router.post('/refresh')
    def refresh_session(request: Request, response: Response, x_mqi_session: str | None = Header(None)):
        # Custom header plus SameSite cookie: browser cross-origin requests need a preflight.
        if x_mqi_session != '1':
            raise HTTPException(403, 'Missing session request header')
        old = request.cookies.get(COOKIE, '')
        if not old or len(old)>128:
            raise reject()
        new = secrets.token_urlsafe(48)
        now = utcnow()
        with engine.begin() as conn:
            session = conn.execute(update(sessions).where(sessions.c.refresh_digest==digest(old),
                sessions.c.revoked_at.is_(None),sessions.c.expires_at>now).values(refresh_digest=digest(new))
                .returning(sessions.c.id,sessions.c.user_id,sessions.c.expires_at)).mappings().one_or_none()
            if session is None:
                raise reject()
            row = conn.execute(select(users).where(users.c.id==session['user_id'],users.c.active.is_(True))).mappings().one_or_none()
            if row is None:
                raise reject()
            audit(conn,row['id'],'auth.refresh',session['id'])
        expiry=session['expires_at']
        if expiry.tzinfo is None:
            expiry=expiry.replace(tzinfo=now.tzinfo)
        return result(response,row,session['id'],new,max(0,int((expiry-now).total_seconds())))

    @router.get('/me')
    def me(response: Response, user=Depends(principal)):
        response.headers['Cache-Control']='no-store'
        return {k:v for k,v in user.items() if k!='sid'}

    @router.get('/audit')
    def audit_log(response: Response, user=Depends(principal)):
        if not allowed(user['role'],'audit:read'):
            raise HTTPException(403,'Forbidden')
        response.headers['Cache-Control']='no-store'
        with engine.connect() as conn:
            return [dict(r) for r in conn.execute(select(audit_events).order_by(audit_events.c.created_at.desc()).limit(100)).mappings()]

    @router.post('/logout', status_code=204)
    def logout(response: Response, user=Depends(principal)):
        with engine.begin() as conn:
            # The login audit event records which authentication method created this session.
            # Match both actor and session; linked users can also have local sessions.
            is_sso = oidc is not None and conn.execute(select(audit_events.c.id).where(
                audit_events.c.actor_id == user['id'],
                audit_events.c.target_id == user['sid'],
                audit_events.c.action == 'auth.oidc_login').limit(1)).first() is not None
            conn.execute(update(sessions).where(sessions.c.id==user['sid']).values(revoked_at=utcnow()))
            audit(conn,user['id'],'auth.logout',user['sid'])
        if is_sso:
            response.headers['X-MQI-Logout-URL'] = logout_url(oidc)
        response.delete_cookie(COOKIE,path='/api/auth',httponly=True,secure=secure_cookie,samesite='strict')
        response.headers['Cache-Control']='no-store'
        response.status_code=204
        return response

    from .user_admin import install_user_admin, install_auth_validation_guard
    install_auth_validation_guard(app)
    install_user_admin(router, engine, principal)
    from .passwords import install_passwords
    install_passwords(router, engine, principal, key, secure_cookie)
    app.include_router(router)
    return read_permission if required else lambda: None
