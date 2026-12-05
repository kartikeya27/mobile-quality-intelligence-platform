# Mobile Quality Intelligence Platform

Enterprise-oriented, local-first mobile CI quality analytics. Version v2.0.0.

MQI normalizes mobile automation results, tracks execution history and classified failure evidence, and exposes quality trends and advisory release-risk information through a FastAPI API and React/TypeScript dashboard.

## Capabilities

- Android, iOS and Espresso automation result ingestion and GitHub Actions integration.
- Complete-snapshot tracking, regression analysis, flaky-test observations and evidence-based quality advisories.
- Optional local-model investigation over bounded, classified evidence; human review remains required.
- Local role-based access, staged Keycloak OIDC/PKCE, MFA policy and backchannel logout.
- PostgreSQL persistence, Prometheus/Grafana monitoring, and separately validated encrypted recovery utilities.

## Architecture

```mermaid
flowchart LR
    CI[Mobile CI workflows] --> I[Result and evidence ingestion]
    I --> DB[(Quality database)]
    DB --> API[FastAPI]
    API --> UI[React dashboard]
    KC[Keycloak] --> API
    API --> AI[Optional local model]
    API --> P[Prometheus]
    P --> G[Grafana]
    P --> AM[Alertmanager]
    DB --> B[Encrypted backup and restore]
    KC --> ID[(Identity database)]
    ID --> B
```

## Local development

Python 3.11, Node.js (use a supported LTS release), Docker Desktop for container and PostgreSQL integration, and Playwright browser binaries for browser testing.

The following dependency setup is for a fresh, isolated development checkout, not an upgrade to an existing installation:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cd frontend
npm ci
npm run build
cd ..
```

The source contains Compose configurations and local bootstrap utilities. Do not run inherited deployment instructions against an existing installation. The portable source distribution has passed GitHub backend, frontend and Chromium integration checks. The separately hardened local identity and recovery deployment requires additional environment-specific configuration. Live identity, notifications and encrypted recovery require separately reviewed configuration and secrets. No operational credentials or databases are bundled.

See [architecture](docs/ARCHITECTURE.md), [deployment](docs/DEPLOYMENT.md), [security](docs/SECURITY.md), [recovery](docs/DISASTER_RECOVERY.md), [testing](docs/TESTING.md) and [changelog](CHANGELOG.md).
