# Disaster recovery

A local encrypted backup pair of MQI and Keycloak PostgreSQL databases was created and restored to isolated databases on December 4, 2026. Checksums, restore checks, and identity verification passed. Eleven recovery unit tests passed. Measured logical restoration was approximately 3.3 seconds for MQI and 3.8 seconds for Keycloak in that local check; this is not a full-service recovery time objective.

Keep encryption keys separate from archives and source control. The tested retention policy previews 7 daily, 4 weekly and 12 monthly backup selections, with overlapping selections possible; deletion was not enabled in the observed run. Independently captured database dumps are not guaranteed to be a single cross-database transactional snapshot. Off-device backups, key escrow and full-service recovery exercises remain unverified.

Host-specific recovery utilities and schedules must be sanitized and tested with generated credentials before they are published. Never copy an existing encryption key, archive, operational manifest or runtime environment into the repository.
