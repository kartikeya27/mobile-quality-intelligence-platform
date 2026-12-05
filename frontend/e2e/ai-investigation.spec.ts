import { test, expect, type Page } from '@playwright/test';
const target={repository:'iOS-framework',environment:'iphone16pro',run_id:'100',artifact_id:'101'};
const evidence={...target,failed:2,classifications:{webdriveragent_startup:2}};
const fixture={generated_at:'2026-11-29T00:00:00Z',observations:{passed:15,failed:2,skipped:1},evidence_records:1,classifications:evidence.classifications,recent_evidence:[evidence],regression:{devices:1,compared_devices:1,incomplete_devices:0,new_regression_candidates:0,recovered_infrastructure_signatures:2},risk:{P0:0,P1:1,P2:0},devices:[],flaky_count:0,flaky_candidates:[],limitations:[]};
async function open(page:Page,role:string){
  await page.route('**/api/auth/refresh',r=>r.fulfill({json:{access_token:'mock-only-token',expires_in:900,user:{id:'test',username:'fixture',role}}}));
  await page.route('**/api/trends?limit=20',r=>r.fulfill({json:{runs:[],latest_complete:[],assessment:[]}}));
  await page.route('**/api/intelligence',r=>r.fulfill({json:fixture}));
  await page.goto('/');
  await page.getByRole('button',{name:'Quality intelligence',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Historical failure signatures'})).toBeVisible();
}
test('engineer runs an evidence-linked investigation and sees fallback guidance',async({page})=>{
  let requests=0;
  await page.route('**/api/intelligence/investigate',r=>{
    expect(r.request().method()).toBe('POST');expect(r.request().postDataJSON()).toEqual(target);requests++;
    return r.fulfill({json:{evidence:target,classifications:evidence.classifications,model:'qwen2.5:3b',model_status:requests===1?'accepted_unverified_advice':'deterministic_fallback',checks:[{category:'webdriveragent_startup',recommendation:'Inspect Xcode diagnostics.'}],limitations:'Observed signatures are not confirmed root causes.'}});
  });
  await open(page,'engineer');
  const panel=page.locator('.mqi-intelligence section').filter({has:page.getByRole('heading',{name:'AI failure investigation'})});
  const button=panel.getByRole('button',{name:'Analyze with AI'});
  await button.click();
  await expect(panel.getByText('AI-ranked checks — unverified advice',{exact:false})).toBeVisible();
  await expect(panel.getByRole('link',{name:'100',exact:true})).toHaveAttribute('href','https://github.com/kartikeya27/iOS-framework/actions/runs/100');
  await button.click();
  await expect(panel.getByText('Local model unavailable or invalid — deterministic checks',{exact:false})).toBeVisible();
  expect(requests).toBe(2);
});
test('viewer has no AI investigation controls',async({page})=>{
  await open(page,'viewer');
  await expect(page.getByRole('button',{name:'Analyze with AI'})).toHaveCount(0);
});
