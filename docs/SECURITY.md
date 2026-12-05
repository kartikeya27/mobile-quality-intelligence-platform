# Security and release limitations

The local staging pilot has HTTPS, role-based authorization, Keycloak OIDC with S256 PKCE, MFA policy, session management and backchannel logout. Keycloak runtime is non-root. The local pilot is not a public internet deployment or production certification.

## Scan evidence (December 4, 2026)

| Scanned image | Critical findings | High findings | Fixes reported for remaining findings |
|---|---:|---:|---:|
| MQI application | 0 | 53 | 0 |
| Patched Keycloak 26.8.2 | 0 | 1 | 0 |

The Keycloak candidate resolved CVE-2026-119373, CVE-2026-119379 and CVE-2026-119586. CVE-2026-91403 in java-21-openjdk-headless remained without a fix reported by Trivy at scan time. These counts apply only to the scanned image builds and database date; they are not a claim that rebuilt images will have the same results. Maintain periodic scans and documented risk review.

Do not commit environment files, tokens, credentials, certificates/private keys, operational dumps, raw evidence, logs, live identity exports or backup encryption keys. Run a secret scanner and manually review all deployment templates and test fixtures. Post-patch live browser SSO/MFA acceptance remains unconfirmed in the supplied evidence. Reboot persistence and off-device recovery/key escrow remain unverified.
