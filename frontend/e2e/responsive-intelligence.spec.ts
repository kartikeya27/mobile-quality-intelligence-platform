import {test,expect} from '@playwright/test';

// Synthetic layout fixture, not real CI data. All API routes are intercepted.
const run='46212806473';
const repositories=['Android-framework','EspressoFramework','iOS-framework'];
const levels=['elevated','lower_observed_risk','high'];
const action='Review skipped tests and investigation priorities; retain full coverage. '+ 'Investigate evidence before making an independent release decision.';
const report={generated_at:'2026-12-04T00:00:00Z',observations:{passed:150,failed:8,skipped:14},evidence_records:1,classifications:{session_creation:1},recent_evidence:[{repository:repositories[0],environment:'api34',run_id:run,artifact_id:'15291766098',failed:1,classifications:{session_creation:1}}],regression:{devices:6,compared_devices:6,incomplete_devices:0,new_regression_candidates:0,recovered_infrastructure_signatures:0},risk:{P0:0,P1:1,P2:5},devices:[],flaky_count:0,flaky_candidates:[],limitations:[],quality_advisory:{policy_version:1,releases:repositories.map((repository,i)=>({repository,level:levels[i],reasons:['investigation_priorities_present'],action,expected_devices:2,observed_devices:2,complete_case_devices:2,comparable_devices:2,coherent_run_id:run,latest_device_failures:i===2?1:0,latest_device_skips:i===0?2:0,historical_flaky_candidates:0,device_runs:[{environment:'api34',run_id:run}]})),signature_groups:{records_examined:0,invalid_records:0,groups:[]},limitations:[]}};

test('release risk cards remain readable at desktop tablet and mobile widths',async({page})=>{
  await page.route('**/api/**',async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==='/api/auth/refresh')return route.fulfill({json:{access_token:'mock-only-token',expires_in:900,user:{id:'fixture',username:'fixture',role:'engineer',sso_managed:false}}});
    if(path==='/api/auth/oidc/config')return route.fulfill({json:{enabled:false}});
    if(path==='/api/trends')return route.fulfill({json:{runs:[],latest_complete:[],assessment:[]}});
    if(path==='/api/intelligence')return route.fulfill({json:report});
    return route.fulfill({status:404,json:{detail:'Unconfigured test route'}});
  });
  await page.setViewportSize({width:1440,height:900});
  await page.goto('/');
  await page.getByRole('button',{name:'Quality intelligence',exact:true}).click();
  const panel=page.locator('.mqi-intelligence section').filter({has:page.getByRole('heading',{name:'Release risk advisory',exact:true})});
  await expect(panel.locator('.mqi-release-card')).toHaveCount(3);
  for(const repo of repositories){
    const card=panel.getByRole('article',{name:repo,exact:true});
    await expect(card.getByText(action,{exact:true})).toBeVisible();
    await expect(card.getByRole('link',{name:run,exact:true}).first()).toHaveAttribute('href',`https://github.com/kartikeya27/${repo}/actions/runs/${run}`);
  }
  for(const [width,columns] of [[1440,3],[768,2],[390,1],[320,1]]){
    await page.setViewportSize({width,height:900});
    await expect.poll(()=>panel.locator('.mqi-release-grid').evaluate(el=>getComputedStyle(el).gridTemplateColumns.split(' ').length)).toBe(columns);
    const overflow=await panel.evaluate(el=>el.scrollWidth>el.clientWidth+1||Array.from(el.querySelectorAll('.mqi-release-card')).some(c=>c.scrollWidth>c.clientWidth+1));
    expect(overflow,`Release panel overflow at ${width}px`).toBe(false);
    const selector=page.getByRole('combobox',{name:/^Failure evidence/});
    const bounds=await selector.boundingBox();
    expect(bounds).not.toBeNull();
    expect(bounds!.x+bounds!.width).toBeLessThanOrEqual(width+1);
  }
  await expect(panel.getByText('elevated',{exact:true})).toBeVisible();
  await expect(panel.getByText('lower observed risk',{exact:true})).toBeVisible();
  await expect(panel.getByText('high',{exact:true})).toBeVisible();
});
