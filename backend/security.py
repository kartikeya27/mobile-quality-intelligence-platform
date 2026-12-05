"""Phase 1 identity storage. No HTTP authentication is enabled by this module."""
import re
from datetime import datetime, timezone
from uuid import uuid4
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, VerificationError, InvalidHashError
from sqlalchemy import (
    MetaData, Table, Column, String, Integer, Boolean, DateTime,
    CheckConstraint, ForeignKey, select, insert, func,
)
from sqlalchemy.exc import IntegrityError

ROLES = frozenset({'admin', 'engineer', 'viewer'})
PERMISSIONS = {
    'viewer': frozenset({'quality:read', 'analysis:read'}),
    'engineer': frozenset({'quality:read', 'analysis:read', 'sync:trigger', 'analysis:generate'}),
    'admin': frozenset({'quality:read', 'analysis:read', 'sync:trigger', 'analysis:generate', 'users:manage', 'audit:read', 'config:manage'}),
}
metadata = MetaData()
versions = Table('security_schema_versions', metadata,
    Column('version', Integer, primary_key=True),
    Column('applied_at', DateTime(timezone=True), nullable=False))
users = Table('security_users', metadata,
    Column('id', String(36), primary_key=True),
    Column('username', String(64), nullable=False, unique=True),
    Column('password_hash', String(512), nullable=False),
    Column('role', String(16), nullable=False),
    Column('active', Boolean, nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False),
    CheckConstraint("role IN ('admin', 'engineer', 'viewer')", name='security_valid_role'))
audit_events = Table('security_audit_events', metadata,
    Column('id', String(36), primary_key=True),
    Column('actor_id', String(36), ForeignKey('security_users.id'), nullable=False),
    Column('action', String(64), nullable=False),
    Column('target_id', String(36), nullable=False),
    Column('created_at', DateTime(timezone=True), nullable=False))
bootstrap_guard = Table('security_bootstrap_guard', metadata,
    Column('id', Integer, primary_key=True),
    CheckConstraint('id = 1', name='security_single_bootstrap'))
_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)

class BootstrapAlreadyCompleted(Exception):
    pass


def utcnow():
    return datetime.now(timezone.utc)


def allowed(role, permission):
    return permission in PERMISSIONS.get(role, frozenset())


def normalize_username(username):
    if not isinstance(username, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{2,63}', username):
        raise ValueError('Username must be 3-64 ASCII letters, digits, dots, underscores or hyphens')
    return username.lower()


def hash_password(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError('Password must contain 12-256 characters')
    return _hasher.hash(password)


def verify_password(encoded, password):
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        return False
    try:
        return _hasher.verify(encoded, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError, TypeError):
        return False


def migrate(engine):
    """Explicit additive migration; does not modify execution tables."""
    with engine.begin() as conn:
        if engine.dialect.name == 'postgresql':
            from sqlalchemy import text
            conn.execute(text('SELECT pg_advisory_xact_lock(741903021)'))
        metadata.create_all(conn)
        applied = set(conn.execute(select(versions.c.version)).scalars())
        if applied - {1, 2, 3}:
            raise RuntimeError('Unsupported security schema version')
        if 1 not in applied:
            conn.execute(insert(versions).values(version=1, applied_at=utcnow()))


def bootstrap_admin(engine, username, password):
    username = normalize_username(username)
    # Hash before opening the transaction; plaintext is never persisted.
    encoded = hash_password(password)
    uid = str(uuid4())
    with engine.begin() as conn:
        if conn.execute(select(func.count()).select_from(users)).scalar_one():
            raise BootstrapAlreadyCompleted('User accounts already exist; bootstrap refused')
        try:
            with conn.begin_nested():
                conn.execute(insert(bootstrap_guard).values(id=1))
        except IntegrityError as exc:
            raise BootstrapAlreadyCompleted('Bootstrap has already completed') from exc
        conn.execute(insert(users).values(id=uid, username=username, password_hash=encoded,
                     role='admin', active=True, created_at=utcnow()))
        conn.execute(insert(audit_events).values(id=str(uuid4()), actor_id=uid,
                     action='admin.bootstrap', target_id=uid, created_at=utcnow()))
    return {'id': uid, 'username': username, 'role': 'admin'}


def status(engine):
    with engine.connect() as conn:
        return {'schema_versions': list(conn.execute(select(versions.c.version).order_by(versions.c.version)).scalars()),
                'users': conn.execute(select(func.count()).select_from(users)).scalar_one(),
                'audit_events': conn.execute(select(func.count()).select_from(audit_events)).scalar_one()}
