"""Aggregate-only staging security telemetry; no credential or identity labels."""
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

ACTIONS = ("auth.login", "auth.login_failed", "auth.oidc_login", "auth.oidc_mfa",
           "auth.oidc_backchannel_logout", "auth.logout", "auth.oidc_unmapped_revoked")
EVENTS = "SELECT action, COUNT(*) FROM security_audit_events WHERE action IN (" + ",".join(":" + f"a{i}" for i in range(len(ACTIONS))) + ") GROUP BY action"
PARAMS = {f"a{i}": action for i, action in enumerate(ACTIONS)}
SESSIONS = """SELECT CASE WHEN s.revoked_at IS NOT NULL THEN 'revoked'
 WHEN s.expires_at <= CURRENT_TIMESTAMP THEN 'expired'
 WHEN NOT u.active THEN 'inactive_user' ELSE 'active' END AS state,
 COUNT(*) FROM security_sessions s JOIN security_users u ON u.id = s.user_id GROUP BY 1"""

class SecurityCollector:
    def __init__(self, engine):
        self.engine = engine

    def describe(self):
        # Registration must not access the database.
        return []

    def collect(self):
        health = GaugeMetricFamily("mqi_security_db_collect_success", "Security database snapshot succeeded")
        try:
            with self.engine.connect() as conn:
                if self.engine.dialect.name == "postgresql":
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                    conn.execute(text("SET LOCAL statement_timeout = '2000ms'"))
                    conn.execute(text("SET LOCAL lock_timeout = '500ms'"))
                events = dict(conn.execute(text(EVENTS), PARAMS).all())
                states = dict(conn.execute(text(SESSIONS)).all())
                receipts = conn.execute(text("SELECT COUNT(*) FROM security_oidc_logout_receipts")).scalar_one()
        except SQLAlchemyError:
            health.add_metric([], 0)
            yield health
            return
        health.add_metric([], 1)
        yield health
        # Gauges deliberately: audit retention or restores can decrease counts.
        audit = GaugeMetricFamily("mqi_security_audit_events", "Retained audit records by fixed action", labels=["action"])
        for action in ACTIONS:
            audit.add_metric([action], events.get(action, 0))
        yield audit
        session = GaugeMetricFamily("mqi_security_sessions", "Persisted MQI sessions by state", labels=["state"])
        for state in ("active", "expired", "revoked", "inactive_user"):
            session.add_metric([state], states.get(state, 0))
        yield session
        count = GaugeMetricFamily("mqi_security_logout_receipts", "Retained unique verified logout receipts")
        count.add_metric([], receipts)
        yield count
