import os
from uuid import uuid4
import pytest
from sqlalchemy import create_engine, select, inspect
from sqlalchemy.schema import CreateSchema, DropSchema
from backend.security import (migrate, bootstrap_admin, status, users, audit_events,
                              hash_password, verify_password, allowed, BootstrapAlreadyCompleted)

@pytest.fixture(params=['sqlite', 'postgresql'])
def engine(request, tmp_path):
    if request.param == 'sqlite':
        e = create_engine(f'sqlite:///{tmp_path / "security.db"}')
        try:
            yield e
        finally:
            e.dispose()
    else:
        url = os.getenv('TEST_DATABASE_URL')
        if not url:
            pytest.skip('Dedicated PostgreSQL test database not configured')
        base = create_engine(url)
        if base.dialect.name != 'postgresql' or base.url.database != 'quality_test':
            base.dispose()
            pytest.fail('PostgreSQL tests require the dedicated quality_test database')
        schema = 'security_test_' + uuid4().hex
        with base.begin() as conn:
            conn.execute(CreateSchema(schema))
        try:
            yield base.execution_options(schema_translate_map={None: schema})
        finally:
            with base.begin() as conn:
                conn.execute(DropSchema(schema, cascade=True))
            base.dispose()


def test_migration_idempotent(engine):
    migrate(engine)
    migrate(engine)
    assert status(engine) == {'schema_versions': [1], 'users': 0, 'audit_events': 0}


def test_bootstrap_hash_and_audit(engine):
    migrate(engine)
    password = 'test-password-not-for-deployment'
    identity = bootstrap_admin(engine, 'Admin', password)
    assert identity['username'] == 'admin'
    assert 'password_hash' not in identity
    with engine.connect() as conn:
        user = conn.execute(select(users)).mappings().one()
        event = conn.execute(select(audit_events)).mappings().one()
    assert user['password_hash'].startswith('$argon2id$')
    assert password not in user['password_hash']
    assert verify_password(user['password_hash'], password)
    assert not verify_password(user['password_hash'], 'incorrect-password')
    assert event['actor_id'] == identity['id'] == event['target_id']
    assert event['action'] == 'admin.bootstrap'
    assert status(engine)['audit_events'] == 1


def test_second_bootstrap_refused(engine):
    migrate(engine)
    bootstrap_admin(engine, 'admin', 'test-password-not-for-deployment')
    with pytest.raises(BootstrapAlreadyCompleted):
        bootstrap_admin(engine, 'other', 'second-password-not-for-deployment')
    assert status(engine)['users'] == status(engine)['audit_events'] == 1


def test_permissions_default_deny():
    assert allowed('viewer', 'quality:read')
    assert not allowed('viewer', 'sync:trigger')
    assert allowed('engineer', 'sync:trigger')
    assert not allowed('engineer', 'users:manage')
    assert allowed('admin', 'users:manage')
    assert not allowed('admin', 'unrecognized:permission')
    assert not allowed('unknown', 'quality:read')


def test_invalid_credentials():
    with pytest.raises(ValueError):
        hash_password('short')
    assert not verify_password('invalid-hash', 'test-password-not-for-deployment')
    from backend.security import normalize_username
    with pytest.raises(ValueError):
        normalize_username('invalid username')
