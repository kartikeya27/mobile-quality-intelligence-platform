# Local security baseline (v1.6.1)

Run from project root with API, web and database containers running. Install tools in a separate environment; do not add scanner dependencies to production requirements.

```sh
python3 -m venv "$HOME/.venvs/mqi-security"
"$HOME/.venvs/mqi-security/bin/python" -m pip install bandit pip-audit
brew install trivy
PATH="$HOME/.venvs/mqi-security/bin:$PATH" python -m scripts.security_check
```

The runner uses the existing npm installation. The frontend needs a current package-lock.json. It does not install or update project dependencies, pull application images, change database data, or send credentials. pip-audit queries public package advisories for the installed package names and versions; npm audit submits dependency metadata to the configured registry; Trivy downloads vulnerability databases. Review organizational policies before running in a confidential project. Use only on your own local instance.

Gate thresholds: Bandit medium/high severity, all pip-audit advisories, npm high/critical (including development dependencies), Trivy high/critical for the running api/web/db images, and HTTP 401 on five protected endpoints. Missing HTTP security headers are advisory only. Exit code 0 = all gates passed; 1 = findings; 2 = incomplete/error (may also have findings). Inspect every check. No automatic fixes. Raw scanner outputs and source snippets are private; share only summary.json initially.

Reports: ~/Library/Logs/mobile-quality/security/<UTC timestamp>/ (private permissions). This is not a complete OWASP audit: no active DAST, Git history secret scan, TLS/HSTS verification, or production approval. Run a separate authenticated security and authorization review before deployment.
