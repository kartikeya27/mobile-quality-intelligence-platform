import { test, expect, type Page } from '@playwright/test';

const endpoint = '**/api/intelligence';
const device = (repository: string, environment: string, priority: string, id: string) => ({
  repository, environment, priority, latest_run_id: id, baseline_run_id: '99',
  reasons: ['retain_full_suite'], target_count: 0, execution_policy: 'retain_full_suite',
});
const fixture = {
  generated_at: '2026-11-29T00:00:00Z', observations: {passed: 15, failed: 2, skipped: 1},
  evidence_records: 1, classifications: {webdriveragent_startup: 2},
  recent_evidence: [{repository: 'iOS-framework', environment: 'iphone16pro', run_id: '100', artifact_id: '101', failed: 2, classifications: {webdriveragent_startup: 2}}],
  regression: {devices: 3, compared_devices: 3, incomplete_devices: 0, new_regression_candidates: 0, recovered_infrastructure_signatures: 2},
  risk: {P0: 0, P1: 1, P2: 2}, devices: [device('iOS-framework','iphone16pro','P1','102'), device('Android-framework','api34','P2','103'), device('EspressoFramework','api35','P2','104')],
  flaky_count: 0, flaky_candidates: [], limitations: ['Priorities are not release approval.'],
};
function panel(page: Page, heading: string) {
  return page.locator('.mqi-intelligence section').filter({has: page.getByRole('heading', {name: heading, exact: true})});
}
function metric(page: Page, label: string) {
  return page.locator('.mqi-intelligence .metrics article').filter({hasText: label}).locator('strong');
}
async function openIntelligence(page: Page) {
  await page.getByRole('button', {name: 'Quality intelligence', exact: true}).click();
  await expect(page.locator('.mqi-intelligence').getByRole('heading', {name: 'Quality intelligence', exact: true})).toBeVisible();
}
async function mockViewer(page: Page) {
  await page.route('**/api/auth/refresh', route => route.fulfill({json: {access_token: 'mock-only-token', expires_in: 900, user: {id: 'test', username: 'fixture', role: 'viewer'}}}));
  await page.route('**/api/trends?limit=20', route => route.fulfill({json: {runs: [], latest_complete: [], assessment: []}}));
}

test('intelligence API rejects unauthenticated access', async ({request}) => {
  expect((await request.get('/api/intelligence')).status()).toBe(401);
});

test('live intelligence metrics match authenticated API and evidence links', async ({page}) => {
  const password = process.env.MQI_E2E_PASSWORD;
  if (!password) throw Error('Set MQI_E2E_PASSWORD for live browser tests.');
  await page.goto('/');
  await page.getByRole('heading', {name: 'Sign in', exact: true}).waitFor();
  await page.getByLabel('Username').fill(process.env.MQI_E2E_USERNAME || 'admin');
  await page.getByLabel('Password', {exact: true}).fill(password);
  await page.getByRole('button', {name: 'Sign in', exact: true}).click();
  const responsePromise = page.waitForResponse(r => new URL(r.url()).pathname === '/api/intelligence' && r.request().method() === 'GET');
  await openIntelligence(page);
  const response = await responsePromise;
  expect(response.status()).toBe(200);
  expect(response.headers()['cache-control']).toContain('no-store');
  const data = await response.json() as typeof fixture;
  const observations = Object.values(data.observations).reduce((a,b) => a+b, 0);
  const failures = Object.values(data.classifications).reduce((a,b) => a+b, 0);
  expect(observations, 'Import individual test history before running this test').toBeGreaterThan(0);
  await expect(metric(page, 'Historical observations')).toHaveText(String(observations));
  await expect(metric(page, 'Classified failures')).toHaveText(String(failures));
  await expect(metric(page, 'New regression candidates')).toHaveText(String(data.regression.new_regression_candidates));
  await expect(metric(page, 'Potential flaky tests')).toHaveText(String(data.flaky_count));
  const priorities = panel(page, 'Investigation priorities');
  await expect(priorities.locator('tbody tr')).toHaveCount(data.devices.length);
  const evidencePanel = panel(page, 'Historical failure signatures');
  await expect(evidencePanel.locator('tbody tr')).toHaveCount(data.recent_evidence.length);
  if (data.recent_evidence.length) {
    const evidence = data.recent_evidence[0];
    const link = evidencePanel.locator('tbody tr').first().getByRole('link', {name: evidence.run_id, exact: true});
    await expect(link).toHaveAttribute('href', `https://github.com/kartikeya27/${evidence.repository}/actions/runs/${evidence.run_id}`);
    await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  }
});

test('viewer intelligence filters priorities and displays no-candidate state', async ({page}) => {
  await mockViewer(page);
  await page.route(endpoint, route => route.fulfill({json: fixture}));
  await page.goto('/');
  await openIntelligence(page);
  await expect(page.getByRole('button', {name: 'User management', exact: true})).toHaveCount(0);
  await expect(page.getByRole('button', {name: 'Audit history', exact: true})).toHaveCount(0);
  const priorities = panel(page, 'Investigation priorities');
  const rows = priorities.locator('tbody tr');
  const filter = priorities.getByLabel('Priority');
  await expect(rows).toHaveCount(3);
  await filter.selectOption('P1');
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText('iOS-framework');
  await filter.selectOption('P2');
  await expect(rows).toHaveCount(2);
  await filter.selectOption('P0');
  await expect(rows).toHaveCount(0);
  await expect(priorities.getByText('No devices match this priority.')).toBeVisible();
  await filter.selectOption('all');
  await expect(rows).toHaveCount(3);
  await expect(panel(page, 'Possible flaky tests').getByText('No candidates meet current criteria. This is not proof that no flaky tests exist.')).toBeVisible();
});

test('intelligence API outage is recoverable with refresh', async ({page}) => {
  await mockViewer(page);
  let fail = true;
  await page.route(endpoint, route => fail ? route.fulfill({status: 503, json: {detail: 'Synthetic outage'}}) : route.fulfill({json: fixture}));
  await page.goto('/');
  await openIntelligence(page);
  await expect(page.locator('.mqi-intelligence').getByRole('alert')).toContainText('Quality intelligence unavailable');
  fail = false;
  await page.getByRole('button', {name: 'Refresh intelligence'}).click();
  await expect(metric(page, 'Historical observations')).toHaveText('18');
  await expect(page.locator('.mqi-intelligence').getByRole('alert')).toHaveCount(0);
});
