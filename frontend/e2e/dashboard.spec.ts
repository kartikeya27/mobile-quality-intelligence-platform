import { test, expect, type Page } from '@playwright/test';

type Run = {
  repository: string; run_id: string; environments: string[];
  missing_environments: string[]; complete: boolean; passed: number;
  failed: number; skipped: number; total: number; pass_rate: number | null;
};
type Trends = { runs: Run[]; latest_complete: Run[]; assessment: unknown[] };
const credentials=()=>{
  const username=process.env.MQI_E2E_USERNAME||'admin';
  const password=process.env.MQI_E2E_PASSWORD;
  if(!password)throw Error('Set MQI_E2E_PASSWORD for live browser tests.');
  return {username,password};
};
async function signIn(page:Page) {
  const {username,password}=credentials();
  await page.getByRole('heading',{name:'Sign in',exact:true}).waitFor();
  await page.getByLabel('Username').fill(username);
  await page.getByLabel('Password').fill(password);
  await page.getByRole('button',{name:'Sign in',exact:true}).click();
}
async function mockSession(page:Page) {
  await page.route('**/api/auth/refresh', route=>route.fulfill({json:{access_token:'mock-only-token',expires_in:900,user:{id:'test',username:'fixture',role:'viewer',sso_managed:false}}}));
}
const endpoint = '**/api/trends?limit=20';
const repo = 'Android-framework';
const complete: Run = { repository: repo, run_id: '100', environments: ['api34', 'api35'], missing_environments: [], complete: true, passed: 8, failed: 2, skipped: 1, total: 11, pass_rate: 80 };
const partial: Run = { ...complete, run_id: '101', environments: ['api34'], missing_environments: ['api35'], complete: false, passed: 4, failed: 0, skipped: 0, total: 4, pass_rate: 100 };
const fixture: Trends = { runs: [complete, partial], latest_complete: [complete], assessment: [] };

function metric(page: Page, label: string) {
  return page.locator('.metrics article').filter({ has: page.getByText(label, { exact: true }) }).locator('strong');
}
async function mock(page: Page, data: Trends) {
  await mockSession(page);
  await page.route(endpoint, route => route.fulfill({ json: data }));
}
async function liveData(page: Page): Promise<Trends> {
  const responsePromise = page.waitForResponse(r => r.url().includes('/api/trends?limit=20') && r.request().method() === 'GET');
  await page.goto('/');
  await signIn(page);
  const response = await responsePromise;
  expect(response.status()).toBe(200);
  const data = await response.json() as Trends;
  expect(data.runs.length, 'Seed real execution history before running browser tests').toBeGreaterThan(0);
  await expect(page.getByRole('heading', { name: 'Latest complete device matrices' })).toBeVisible();
  return data;
}

test('live dashboard loads through Nginx and API', async ({ page, request }) => {
  const health = await request.get('/api/health');
  expect(health.ok()).toBeTruthy();
  expect(await health.json()).toEqual({ status: 'ok' });
  await liveData(page);
  await expect(page.getByRole('heading', { name: 'Quality intelligence', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Historical pass rate' })).toBeVisible();
  await expect(page.getByRole('table')).toBeVisible();
});

test('live latest complete metrics match API totals', async ({ page }) => {
  const data = await liveData(page);
  expect(data.latest_complete.length).toBeGreaterThan(0);
  const totals = data.latest_complete.reduce((a, r) => ({ passed: a.passed+r.passed, failed: a.failed+r.failed, skipped: a.skipped+r.skipped }), { passed: 0, failed: 0, skipped: 0 });
  await expect(metric(page, 'Passed')).toHaveText(String(totals.passed));
  await expect(metric(page, 'Failed')).toHaveText(String(totals.failed));
  await expect(metric(page, 'Skipped')).toHaveText(String(totals.skipped));
  const executed = totals.passed + totals.failed;
  await expect(metric(page, 'Pass rate')).toHaveText(executed ? `${(100*totals.passed/executed).toFixed(1)}%` : '—');
});

test('live repository filter limits run inventory', async ({ page }) => {
  const data = await liveData(page);
  const rows = data.runs.filter(r => r.repository === repo);
  expect(rows.length).toBeGreaterThan(0);
  await page.getByRole('combobox').selectOption(repo);
  await expect(page.locator('tbody tr')).toHaveCount(rows.length);
  for (const row of await page.locator('tbody tr').all()) await expect(row.locator('td').first()).toHaveText(repo);
  await page.getByRole('combobox').selectOption('all');
  await expect(page.locator('tbody tr')).toHaveCount(data.runs.length);
});

test('live evidence links point to correct workflow runs', async ({ page }) => {
  const data = await liveData(page);
  const run = data.runs[0];
  const link = page.getByRole('link', { name: `Run ${run.run_id}`, exact: true });
  await expect(link).toHaveAttribute('href', `https://github.com/kartikeya27/${run.repository}/actions/runs/${run.run_id}`);
  await expect(link).toHaveAttribute('target', '_blank');
});

test('mocked newer partial run excluded from complete totals', async ({ page }) => {
  await mock(page, fixture);
  await page.goto('/');
  await page.getByRole('combobox').selectOption(repo);
  await expect(page.getByText('1 newer partial run(s) are excluded from these totals.', { exact: false })).toBeVisible();
  await expect(metric(page, 'Passed')).toHaveText('8');
  await expect(metric(page, 'Failed')).toHaveText('2');
  await expect(metric(page, 'Skipped')).toHaveText('1');
  await expect(metric(page, 'Pass rate')).toHaveText('80.0%');
  await expect(page.getByText('Missing: api35', { exact: true })).toBeVisible();
  await expect(page.getByRole('img', { name: 'Pass rate by run ID; incomplete runs are marked and are not joined' })).toBeVisible();
});

test('mocked empty history shows empty state', async ({ page }) => {
  await mock(page, { runs: [], latest_complete: [], assessment: [] });
  await page.goto('/');
  await expect(page.getByText('No execution reports imported.', { exact: true })).toBeVisible();
  await expect(page.locator('.metrics')).toHaveCount(0);
});

test('mocked API error recovers through refresh', async ({ page }) => {
  await mockSession(page);
  let requests = 0;
  await page.route(endpoint, route => ++requests === 1 ? route.fulfill({ status: 503, json: { detail: 'synthetic outage' } }) : route.fulfill({ json: fixture }));
  await page.goto('/');
  await expect(page.getByRole('alert')).toHaveText('Unable to retrieve execution reports.');
  await page.getByRole('button', { name: 'Refresh reports' }).click();
  await expect(page.getByRole('heading', { name: 'Latest complete device matrices' })).toBeVisible();
  await expect(page.getByRole('alert')).toHaveCount(0);
  expect(requests).toBe(2);
});


test('unauthenticated quality APIs reject requests', async ({page,request})=>{
  expect((await request.get('/api/trends?limit=20')).status()).toBe(401);
  expect((await request.get('/api/executions')).status()).toBe(401);
  await page.goto('/');
  await expect(page.getByRole('heading',{name:'Sign in',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Quality intelligence',exact:true})).toHaveCount(0);
});

test('administrator restores session after reload and signs out', async ({page})=>{
  await page.goto('/');
  await signIn(page);
  await expect(page.getByRole('heading',{name:'Quality intelligence',exact:true})).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading',{name:'Quality intelligence',exact:true})).toBeVisible();
  await page.getByRole('button',{name:'Audit history',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Security audit history'})).toBeVisible();
  await expect(page.getByRole('table')).toBeVisible();
  await page.getByRole('button',{name:'Sign out',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Sign in',exact:true})).toBeVisible();
  await page.reload();
  await expect(page.getByRole('heading',{name:'Sign in',exact:true})).toBeVisible();
});

test('viewer does not see administrator audit controls',async({page})=>{
  await mockSession(page);
  await page.route(endpoint,route=>route.fulfill({json:fixture}));
  await page.goto('/');
  await expect(page.getByRole('heading',{name:'Quality intelligence',exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:'Audit history',exact:true})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'User management',exact:true})).toHaveCount(0);
});

// Read-only live administrator test: no fixture accounts in the active database.
test('administrator can access user management',async({page})=>{
  await page.goto('/');
  await signIn(page);
  await page.getByRole('button',{name:'User management',exact:true}).click();
  await expect(page.getByRole('heading',{name:'User management',exact:true})).toBeVisible();
  await expect(page.getByRole('cell',{name:'Protected',exact:true}).first()).toBeVisible();
  await expect(page.getByRole('button',{name:'Create account',exact:true})).toBeVisible();
});


test('rate-limited login displays retry guidance', async ({page}) => {
  await page.route('**/api/auth/refresh', route => route.fulfill({status:401, json:{detail:'No session'}}));
  await page.route('**/api/auth/login', route => route.fulfill({status:429, headers:{'Retry-After':'30'}, json:{detail:'Too many sign-in attempts'}}));
  await page.goto('/');
  await page.getByLabel('Username').fill('fixture');
  await page.getByLabel('Password').fill('synthetic-test-password');
  await page.getByRole('button',{name:'Sign in',exact:true}).click();
  await expect(page.getByRole('alert')).toHaveText('Too many sign-in attempts. Try again in a minute.');
  await expect(page.getByRole('heading',{name:'Sign in',exact:true})).toBeVisible();
});

// Mocked password mutation: never change the live administrator password in CI.
test('password change signs out after successful server response',async({page})=>{
  await mock(page,fixture);
  await page.route('**/api/auth/password',route=>route.fulfill({status:204}));
  await page.goto('/');
  await page.getByRole('button',{name:'Change password',exact:true}).click();
  await page.getByLabel('Current password',{exact:true}).fill('synthetic-old-password');
  await page.getByLabel('New password',{exact:true}).fill('synthetic-new-password');
  await page.getByLabel('Confirm new password',{exact:true}).fill('synthetic-mismatch');
  await page.getByRole('button',{name:'Update password'}).click();
  await expect(page.getByRole('alert')).toHaveText('New passwords do not match.');
  await page.getByLabel('Confirm new password',{exact:true}).fill('synthetic-new-password');
  await page.getByRole('button',{name:'Update password'}).click();
  await expect(page.getByRole('heading',{name:'Sign in',exact:true})).toBeVisible();
  await expect(page.getByRole('alert')).toHaveText('Password changed. Sign in with your new password.');
});
