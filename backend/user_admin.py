"""Administrator-only management of non-administrator accounts."""
from typing import Literal
from uuid import uuid4
from fastapi import Depends, HTTPException, Response, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ConfigDict, StrictBool
from sqlalchemy import select, insert, update
from sqlalchemy.exc import IntegrityError
from .security import users, normalize_username, hash_password, utcnow, allowed
from .auth import sessions, audit
from .identity_policy import SSO_ONLY

class CreateUser(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=12, max_length=256)
    role: Literal['engineer', 'viewer']

class UpdateUser(BaseModel):
    model_config = ConfigDict(extra='forbid')
    role: Literal['engineer', 'viewer']
    active: StrictBool

PUBLIC = (users.c.id, users.c.username, users.c.role, users.c.active, users.c.created_at,
          (users.c.password_hash == SSO_ONLY).label('sso_managed'))

def install_auth_validation_guard(app):
    @app.exception_handler(RequestValidationError)
    async def redact_auth_validation(request: Request, exc: RequestValidationError):
        # Pydantic errors may otherwise echo password input or the whole body.
        if request.url.path.startswith('/api/auth/'):
            return JSONResponse(status_code=422, content={'detail':'Invalid authentication or account request'},
                                headers={'Cache-Control':'no-store'})
        return await request_validation_exception_handler(request, exc)


def install_user_admin(router, engine, principal):
    def administrator(user=Depends(principal)):
        if not allowed(user['role'], 'users:manage'):
            raise HTTPException(403, 'Forbidden')
        return user

    def check_actor(conn, actor):
        # Recheck actor at mutation time; lock its account against concurrent changes.
        row = conn.execute(select(users.c.role, users.c.active).where(
            users.c.id == actor['id']).with_for_update()).mappings().one_or_none()
        if not row or not row['active'] or not allowed(row['role'], 'users:manage'):
            raise HTTPException(403, 'Forbidden')

    @router.get('/users')
    def list_users(response: Response, actor=Depends(administrator)):
        response.headers['Cache-Control'] = 'no-store'
        with engine.connect() as conn:
            return [dict(r) for r in conn.execute(select(*PUBLIC).order_by(users.c.username)).mappings()]

    @router.post('/users', status_code=201)
    def create_user(body: CreateUser, response: Response, actor=Depends(administrator)):
        response.headers['Cache-Control'] = 'no-store'
        try:
            username = normalize_username(body.username)
            encoded = hash_password(body.password)
        except ValueError:
            raise HTTPException(422, 'Invalid username or password format')
        uid = str(uuid4())
        try:
            with engine.begin() as conn:
                check_actor(conn, actor)
                row = conn.execute(insert(users).values(id=uid, username=username,
                    password_hash=encoded, role=body.role, active=True, created_at=utcnow())
                    .returning(*PUBLIC)).mappings().one()
                audit(conn, actor['id'], 'users.create', uid)
        except IntegrityError:
            raise HTTPException(409, 'Username unavailable')
        return dict(row)

    @router.patch('/users/{user_id}')
    def update_user(user_id: str, body: UpdateUser, response: Response, actor=Depends(administrator)):
        response.headers['Cache-Control'] = 'no-store'
        with engine.begin() as conn:
            check_actor(conn, actor)
            row = conn.execute(select(*PUBLIC).where(users.c.id == user_id).with_for_update()).mappings().one_or_none()
            if row is None:
                raise HTTPException(404, 'Account not found')
            # Protect every administrator; no admin elevation/demotion via this API.
            if row['role'] == 'admin':
                raise HTTPException(403, 'Administrator accounts are protected')
            if row['role'] == body.role and row['active'] == body.active:
                return dict(row)
            updated = conn.execute(update(users).where(users.c.id == user_id)
                .values(role=body.role, active=body.active).returning(*PUBLIC)).mappings().one()
            conn.execute(update(sessions).where(sessions.c.user_id == user_id,
                sessions.c.revoked_at.is_(None)).values(revoked_at=utcnow()))
            audit(conn, actor['id'], 'users.update', user_id)
        return dict(updated)
