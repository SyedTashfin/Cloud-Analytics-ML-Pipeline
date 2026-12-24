import { test, expect } from '@playwright/test';
import { readFileSync } from 'node:fs';
const replay=JSON.parse(readFileSync(new URL('../public/replay.json',import.meta.url),'utf8'));

test('default recorded report uses exact source figures and no local-run controls',async({page})=>{
  await page.goto('/');
  await expect(page.getByRole('heading',{name:'Conversion investigation'})).toBeVisible();
  await expect(page.locator('.metric').nth(0)).toContainText('41%');
  await expect(page.locator('.metric').nth(1)).toContainText('22%');
  await expect(page.locator('.delta')).toContainText('−19.0');
  await expect(page.locator('.contribution')).toContainText('−10 pp');
  await expect(page.locator('.contribution')).toContainText('−9 pp');
  await expect(page.locator('.inspector-footer')).toContainText('4 model calls');
  await expect(page.getByRole('button',{name:'Run locally'})).toHaveCount(0);
  await page.getByRole('button',{name:'Open evidence'}).click();
  await expect(page.getByText('200 total · 200 in window')).toBeVisible();
  await page.getByText('Analyst — ok',{exact:true}).click();
  await expect(page.getByText('E08',{exact:true})).toBeVisible();
  await page.getByText('Published evidence ledger (13)').click();
  await expect(page.locator('.claim-list')).toContainText('before.numerator');
});

test('each frozen scenario and execution mode displays its recorded status and model calls',async({page})=>{
  await page.goto('/');
  await expect(page.getByRole('heading',{name:'Conversion investigation'})).toBeVisible();
  for(const mode of ['baseline','single','multi']){
    await page.getByRole('combobox',{name:'Mode',exact:true}).selectOption(mode);
    for(const scenario of replay.scenarios){
      await page.getByRole('combobox',{name:'Case',exact:true}).selectOption(scenario.case_id);
      const run=replay.runs[mode][scenario.case_id];
      await expect(page.locator('.inspector-footer')).toContainText(run.telemetry.model_calls+' model calls');
      if(run.status==='verified'){
        const comparison=run.evidence.find(x=>x.kind==='comparison');
        await expect(page.locator('.metric').nth(0)).toContainText(comparison.before.numerator+' / '+comparison.before.denominator+' sessions');
        await expect(page.locator('.metric').nth(1)).toContainText(comparison.after.numerator+' / '+comparison.after.denominator+' sessions');
        await expect(page.locator('.cohort-table tbody tr')).toHaveCount(2);
      }else{
        await expect(page.getByRole('heading',{name:'Comparison withheld'})).toBeVisible();
        await expect(page.locator('.metrics,.contribution,.cohort-table')).toHaveCount(0);
      }
    }
  }
});

test('mobile readable without horizontal overflow, evidence button scrolls to inspector',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.goto('/');
  await expect(page.getByRole('heading',{name:'Conversion investigation'})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(390);
  await page.getByRole('button',{name:'Open evidence'}).click();
  await expect(page.getByRole('heading',{name:'Evidence and run trace'})).toBeInViewport();
  await expect(page.getByText('200 total · 200 in window')).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(390);
});

test('explicit local capability detection, live execution, and replay switch',async({page})=>{
  const recorded=replay.runs.multi['v2-05'];
  await page.route('**/api/scenarios',route=>route.fulfill({json:{local_available:true,scenarios:replay.scenarios,modes:['baseline','single','multi']}}));
  await page.route('**/api/run',route=>{
    expect(route.request().postDataJSON()).toEqual({case_id:'v2-05',mode:'multi'});
    return route.fulfill({json:{...recorded,execution:'local_live'}});
  });
  await page.goto('/');
  await expect(page.getByRole('button',{name:'Run locally'})).toBeVisible();
  await page.getByRole('button',{name:'Run locally'}).click();
  await expect(page.getByText('Local run',{exact:true})).toBeVisible();
  await expect(page.locator('.inspector-footer')).toContainText('Local synthetic execution');
  await page.getByRole('button',{name:'Recorded replay'}).click();
  await expect(page.getByText('Recorded run',{exact:true})).toBeVisible();
});

test('failed local run leaves the recorded report and labels the failure',async({page})=>{
  await page.route('**/api/scenarios',route=>route.fulfill({json:{local_available:true,scenarios:replay.scenarios,modes:['baseline','single','multi']}}));
  await page.route('**/api/run',route=>route.fulfill({status:500,json:{error:'investigation_failed'}}));
  await page.goto('/');
  await page.getByRole('button',{name:'Run locally'}).click();
  await expect(page.getByRole('alert')).toContainText('Local run did not complete');
  await expect(page.getByText('Recorded run',{exact:true})).toBeVisible();
  await expect(page.locator('.delta')).toContainText('−19.0');
});

test('missing replay displays a failure, not fabricated demo values',async({page})=>{
  await page.route('**/replay.json',route=>route.fulfill({status:404}));
  await page.goto('/');
  await expect(page.getByRole('alert')).toContainText('could not be loaded');
  await expect(page.locator('.metrics,.contribution,.cohort-table')).toHaveCount(0);
});
