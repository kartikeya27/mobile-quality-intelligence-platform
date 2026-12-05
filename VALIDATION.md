# Version 0.2 validation

- Python: 17 tests passed and 1 PostgreSQL integration test skipped (dedicated database not available).
- Four new genuine CI artifact ZIPs parsed; combined history contains ten normalized records across five workflow runs. Historical total: 86 passed, 0 failed, 6 skipped. Latest complete matrices: 52 passed, 0 failed, 4 skipped.
- SQLite import: first import inserted 10 records; repeated import inserted zero. Historical API ordering and partial-matrix exclusion tested.
- GitHub collection and model calls tested using mocks; live GitHub CLI synchronization and real Ollama inference not executed in this environment. The actual history came from downloaded GitHub artifacts.
- TSX syntax transpilation succeeded with zero diagnostics. This is not a full TypeScript type-check or Vite build; npm dependencies are unavailable here.
- Compose YAML and GitHub workflow YAML parsed successfully. Docker, PostgreSQL service, and browser rendering were not run in this environment. A dedicated PostgreSQL integration test and frontend build job are included for execution when pushed to GitHub.
- No new repository or live deployment created. Local-only MVP; multi-user RBAC and production security review remain outstanding.
