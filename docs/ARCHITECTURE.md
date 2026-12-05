# Architecture

The platform separates ingestion, normalized execution and case history, classified evidence, application identity, advisory analysis and observability. Mobile automation CI artifacts supply test outcomes. Complete snapshots drive trends; incomplete data is not silently counted as complete. Records use repository/run/environment identity and repeated identical imports are idempotent.

FastAPI provides authenticated APIs and the React/TypeScript frontend displays evidence, trends, quality intelligence and responsive risk cards. The locally validated staging system uses separate PostgreSQL databases for MQI and Keycloak. Caddy terminates local HTTPS, with a private identity backchannel. Keycloak handles OIDC while MQI local account linkage and roles remain authoritative. Privileged access and local break-glass access require separate operational controls.

Advisories summarize classified signatures and bounded heuristics. The optional local model ranks predefined investigation checks, not arbitrary operational commands. A risk advisory is not a release approval or proof of root cause.

Prometheus collects health and metrics; Grafana displays operational dashboards and Alertmanager routes configured alerts. Scheduled synchronization and recovery are external operational utilities requiring reviewed configuration before inclusion in a portable deployment.
