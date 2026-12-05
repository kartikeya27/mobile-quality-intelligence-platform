"""One-way enrollment of explicit SSO accounts; no local password fallback."""
import json
import os
from uuid import UUID
from sqlalchemy import select, update
from .security import users, utcnow

# Not a valid Argon2 hash. Existing local hashes are deliberately discarded.
SSO_ONLY = '!mqi-sso-only:v1'


def configured_links():
    raw = os.getenv('MQI_OIDC_LINKS_JSON')
    if raw is None:
        return {}
    links = json.loads(raw)
    if not isinstance(links, dict) or any(
        not isinstance(k, str) or not k or not isinstance(v, str)
        for k, v in links.items()
    ):
        raise ValueError('Explicit subject-to-MQI-ID mapping required')
    if any(str(UUID(v)) != v for v in links.values()) or len(set(links.values())) != len(links):
        raise ValueError('Links require unique canonical MQI UUIDs')
    return links


def sso_managed(row):
    return row['password_hash'] == SSO_ONLY


def enroll(engine, links, sessions, audit):
    """Mark mapped users transactionally before serving requests.

    Never clear markers on missing mappings or disabled SSO. Invalidate all
    previously issued sessions on first enrollment, including legacy local ones.
    No automatic conversion back to local authentication is provided.
    """
    if not links:
        return
    with engine.begin() as conn:
        for uid in sorted(links.values()):
            row = conn.execute(select(users).where(users.c.id == uid).with_for_update()).mappings().one_or_none()
            if row is None or row['role'] not in ('engineer', 'viewer'):
                raise RuntimeError('SSO mapping must reference an existing non-administrator account')
            if sso_managed(row):
                continue
            conn.execute(update(users).where(users.c.id == uid).values(password_hash=SSO_ONLY))
            conn.execute(update(sessions).where(sessions.c.user_id == uid,
                sessions.c.revoked_at.is_(None)).values(revoked_at=utcnow()))
            audit(conn, uid, 'auth.sso_policy_enrolled', uid)
