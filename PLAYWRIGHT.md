# Dashboard browser automation

The suite has four live-stack tests (Nginx/API health and dashboard, metrics, repository filter, evidence links) and three isolated response-mocking tests (partial matrix, empty history, recovery from API failure). It performs no writes to the application database. Mocked scenarios do not alter the running API. Chromium is the only configured browser.

From project root with Docker services running and verified-ci-history.json imported:

```bash
cd frontend
npm install --save-dev --save-exact @playwright/test
npx playwright install chromium
npx playwright test
npx playwright show-report
```

Commit the updated package.json and generated package-lock.json before enabling the included GitHub workflow. It uses npm ci and a fresh database in the hosted runner. Add frontend/playwright-report/ and frontend/test-results/ to .gitignore; also exclude them from the frontend Docker build context. The browser suite has not been executed in the assistant environment. The user's previous 18 backend tests are independently verified from their terminal logs.
