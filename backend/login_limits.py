"""Shared, atomic fixed-window login admission limits (not IP-based)."""
import hashlib
import hmac
import time
from sqlalchemy import (MetaData, Table, Column, String, Integer, BigInteger,
                        select, insert, delete, and_, or_, case, text)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from .security import versions, utcnow

WINDOW_SECONDS = 60
ACCOUNT_LIMIT = 20
GLOBAL_LIMIT = 120
metadata = MetaData()
counters = Table('security_login_limits', metadata,
    Column('scope', String(80), primary_key=True),
    Column('window', BigInteger, nullable=False, index=True),
    Column('attempts', Integer, nullable=False))


def migrate_login_limits(engine):
    with engine.begin() as conn:
        if engine.dialect.name == 'postgresql':
            conn.execute(text('SELECT pg_advisory_xact_lock(741903021)'))
        applied = set(conn.execute(select(versions.c.version)).scalars())
        if not {1, 2} <= applied or applied - {1, 2, 3}:
            raise RuntimeError('Security schema versions 1 and 2 required')
        metadata.create_all(conn)
        if 3 not in applied:
            conn.execute(insert(versions).values(version=3, applied_at=utcnow()))


def _reserve(conn, scope, window, maximum):
    factory = {'sqlite': sqlite_insert, 'postgresql': pg_insert}[conn.dialect.name]
    stmt = factory(counters).values(scope=scope, window=window, attempts=1)
    stmt = stmt.on_conflict_do_update(
        index_elements=[counters.c.scope],
        set_={'window': window, 'attempts': case(
            (counters.c.window < window, 1), else_=counters.c.attempts + 1)},
        where=or_(counters.c.window < window,
            and_(counters.c.window == window, counters.c.attempts < maximum))
    ).returning(counters.c.attempts)
    return conn.execute(stmt).scalar_one_or_none()


def _now():
    return int(time.time())


def admit_login(engine, username, signing_key):
    """Reserve capacity before Argon2; return retry seconds, or zero if admitted.

    Every syntactically valid login request counts, including successful ones.
    Invalid and unknown usernames are treated the same as known usernames.
    Global admission bounds the number of account counter rows per window.
    """
    now = _now()
    window = now // WINDOW_SECONDS
    retry = WINDOW_SECONDS - now % WINDOW_SECONDS
    scope = 'account:' + hmac.new(signing_key.encode(), username.encode(), hashlib.sha256).hexdigest()
    with engine.begin() as conn:
        # Always reserve global capacity first, so lock acquisition order is stable.
        global_count = _reserve(conn, 'global', window, GLOBAL_LIMIT)
        if global_count is None:
            return retry
        if global_count == 1:
            conn.execute(delete(counters).where(counters.c.window < window - 1))
        count = _reserve(conn, scope, window, ACCOUNT_LIMIT)
        return retry if count is None else 0
