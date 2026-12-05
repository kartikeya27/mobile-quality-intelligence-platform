# Deployment

This source release is assembled from locally tested source plus additional monitoring definitions. Existing stable and staging installations are not modified by the release packaging process.

Core dependency setup is in the README. The core Docker images and GitHub CI stack have passed clean-checkout validation. Optional monitoring and identity deployment configurations require environment-specific review. Use explicit project names, generated credentials, isolated volumes and loopback bindings for development. Do not run operational commands against existing project names or reuse existing database volumes. Never expose the local pilot directly to the public internet.

The live staging identity deployment used Keycloak 26.8.2, an ARM64 hardened candidate, PostgreSQL, a local Caddy TLS configuration and explicit account links. The tested image overlays and host-specific pilot scripts are not a reproducible portable build yet. They must be reviewed and parameterized before inclusion. Generate secrets and certificates locally; do not copy the operational configuration into this repository.

Release gate: fresh checkout, reproducible build, synthetic fixture/bootstrap validation, backend and browser regression, config review and successful CI. Verify live SSO/MFA independently.
