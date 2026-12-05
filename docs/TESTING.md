# Test evidence

Local validation before release consolidation (December 4, 2026):

- Backend: 218 tests passed in the PostgreSQL-enabled regression; SQLite paths were also exercised in development. No skips in the reported 218-test run.
- Browser: final Chromium, Firefox and WebKit gates passed. Expected 20 cases per browser; the supplied final summary does not state the individual counts. The isolated FastAPI/SQLite harness used classified evidence copied read-only from staging. It did not test the deployed Caddy/Keycloak browser login path.
- Recovery: 11 tests passed, plus isolated encrypted database restoration checks.
- Monitoring: 10/10 targets up, 23/23 rules healthy, eight registered LaunchAgents; recent CI mirror and notification records confirmed successful processing. Registration alone does not establish reboot persistence.

## Clean-checkout gate

GitHub clean-checkout validation passed for the core source distribution. Inspect fixture references, replace or explicitly approve any required data with safe test fixtures, and ensure the CI workflows do not rely on local files. Run the backend suite explicitly with `python -m pytest tests/ -q -rs` after isolated database/fixture setup. Use an isolated browser test server; never run browser mutation tests against live accounts or data. Run the relevant PostgreSQL integration and all three browser projects. Verify deployed HTTPS login, logout, viewer permissions and administrator MFA separately.

## GitHub CI verification

- Backend regression: 218 passed.
- Chromium end-to-end regression: 20 passed.
- React and TypeScript production build: passed.
- Backend and frontend Docker builds: passed.
- Isolated PostgreSQL and security schema initialization: passed.
- Synthetic case-history and classified-evidence fixtures: passed.

CI evidence commit: 2cbaf4c13a4c02a453aed9057b0981000ba5beae.

The source release does not certify a production deployment or
replace independent live SSO, MFA and disaster-recovery acceptance.
