# Local API performance baseline (v1.6.0)

Run from project root with the app available through Nginx on localhost:8080.
Use an existing viewer account, enter the password at the hidden terminal prompt.

```sh
python -m scripts.performance_check --users 4 --rounds 15
```

Default: four independently authenticated sessions sharing one account, 15 rounds of three read-only endpoints, 250ms pause after each request, maximum 120 seconds issuing requests. Each endpoint gets 60 attempts if the budget completes. Login and logout are not included in measured latencies; these operations produce ordinary session/audit writes. On authentication or rate-limit errors, stop rather than retry. Each known session is logged out on normal completion/failure; interruption or network failure can prevent cleanup.

Gate: all expected requests attempted, at least 20 successful observations per route, zero error rate and P95 <= 500ms per route, plus successful setup and cleanup. This is a provisional local target, not a production SLO. P99 with 60 samples is only descriptive. Response shape validation is included in latency; this is not a correctness proof. Reports are JSON and standalone HTML, in timestamped private directories under `~/Library/Logs/mobile-quality/performance`. No tokens, passwords, user names, or response bodies are included. Nonzero exit means the gate failed or the runner could not finish. Do not repeat tests quickly if login returns 429; existing application rate limits apply. Run on local test data with Docker and the hourly scheduler idle for a comparable baseline. Do not use against production.

Optional higher local load: `python -m scripts.performance_check --users 8 --rounds 20 --pause 0.25`. Do this separately, after the first test passes and the login rate limit window has reset. Maximum eight sessions and 50 rounds. Tests: `python -m pytest tests/test_performance_check.py -q`. No third-party load runner required. Locust, distributed load, commit-aware benchmark comparisons, DB pool telemetry, and CI quality gates are separate enhancements.
