"""Authenticated password changes and administrator-assisted resets."""
from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from .security import users, hash_password, verify_password, utcnow
from .auth import sessions, audit, COOKIE
from .login_limits import admit_login
from .identity_policy import sso_managed

class ChangePassword(BaseModel):
    model_config = ConfigDict(extra='forbid')
    current_password: str = Field(max_length=256)
    new_password: str = Field(min_length=12, max_length=256)

class ResetPassword(BaseModel):
    model_config = ConfigDict(extra='forbid')
    administrator_password: str = Field(max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


def install_passwords(router, engine, principal, key, secure_cookie):
    def admin(actor=Depends(principal)):
        if actor['role'] != 'admin':
            raise HTTPException(403, 'Forbidden')
        return actor

    def admission(actor):
        retry = admit_login(engine, actor['username'], key)
        if retry:
            raise HTTPException(429, 'Too many authentication attempts', headers={
                'Retry-After': str(retry), 'Cache-Control': 'no-store'})

    def locked_actor(conn, actor):
        row = conn.execute(select(users).where(users.c.id == actor['id']).with_for_update()).mappings().one_or_none()
        live = conn.execute(select(sessions.c.id).where(sessions.c.id == actor['sid'],
            sessions.c.user_id == actor['id'], sessions.c.revoked_at.is_(None),
            sessions.c.expires_at > utcnow())).scalar_one_or_none()
        if not row or not row['active'] or not live:
            raise HTTPException(401, 'Invalid credentials or session')
        return row

    def replace(conn, target, encoded):
        conn.execute(update(users).where(users.c.id == target).values(password_hash=encoded))
        conn.execute(update(sessions).where(sessions.c.user_id == target,
            sessions.c.revoked_at.is_(None)).values(revoked_at=utcnow()))

    @router.post('/password', status_code=204)
    def change(body: ChangePassword, response: Response, actor=Depends(principal)):
        admission(actor)
        with engine.begin() as conn:
            row = locked_actor(conn, actor)
            if sso_managed(row):
                raise HTTPException(403, 'Password is managed by Keycloak')
            if body.current_password == body.new_password:
                raise HTTPException(422, 'Choose a different password')
            valid = verify_password(row['password_hash'], body.current_password)
            if valid:
                replace(conn, actor['id'], hash_password(body.new_password))
                audit(conn, actor['id'], 'auth.password_changed', actor['id'])
            else:
                audit(conn, actor['id'], 'auth.password_change_failed', actor['id'])
        if not valid:
            raise HTTPException(403, 'Current password is incorrect')
        response.delete_cookie(COOKIE, path='/api/auth', httponly=True,
                               secure=secure_cookie, samesite='strict')
        response.headers['Cache-Control'] = 'no-store'
        response.status_code = 204
        return response

    @router.post('/users/{user_id}/password', status_code=204)
    def reset(user_id: str, body: ResetPassword, response: Response, actor=Depends(admin)):
        admission(actor)
        with engine.begin() as conn:
            row = locked_actor(conn, actor)
            if row['role'] != 'admin' or sso_managed(row):
                raise HTTPException(403, 'Forbidden')
            valid = verify_password(row['password_hash'], body.administrator_password)
            if not valid:
                audit(conn, actor['id'], 'users.password_reset_failed', actor['id'])
            else:
                target = conn.execute(select(users).where(users.c.id == user_id).with_for_update()).mappings().one_or_none()
                if target is None:
                    raise HTTPException(404, 'Account not found')
                if target['role'] == 'admin':
                    raise HTTPException(403, 'Administrator accounts are protected')
                if sso_managed(target):
                    raise HTTPException(403, 'Password is managed by Keycloak')
                if verify_password(target['password_hash'], body.new_password):
                    raise HTTPException(422, 'Choose a different password')
                replace(conn, user_id, hash_password(body.new_password))
                audit(conn, actor['id'], 'users.password_reset', user_id)
        if not valid:
            raise HTTPException(403, 'Administrator password is incorrect')
        response.headers['Cache-Control'] = 'no-store'
        response.status_code = 204
        return response
