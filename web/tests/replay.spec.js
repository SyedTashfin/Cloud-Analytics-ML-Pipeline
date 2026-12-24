import { test, expect } from '@playwright/test';
import { readFileSync } from 'node:fs';
const replay=JSON.parse(readFileSync(new URL('../public/replay.json',import.meta.url),'utf8'));
const labels=['Stable conversion','Cohort reversal','Offsetting effects','Conversion improvement','Conversion decline','Zero conversion','Traffic-mix decline','Minimum sample','Missing after period','Duplicate session','Purchase count mismatch','Outside date windows'];
const modeLabel={baseline:'Baseline',single:'Single analyst',multi:'Specialist pair'};
async function selectCase(page,scenario){const i=replay.scenarios.findIndex(x=>x.case_id===scenario.case_id);await page.getByRole('button',{name:labels[i],exact:true}).click();}
async function selectMode(page,mode){await page.getByRole('button',{name:modeLabel[mode],exact:true}).click();}
test('default replay renders actual four-stage waterfall and source evidence',async({page})=>{
  await page.goto('/');
  await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
  await expect(page.locator('.metric').nth(0)).toHaveText('41%');
  await expect(page.locator('.metric').nth(1)).toHaveText('22%');
  await expect(page.locator('.delta')).toHaveText('−19 pp');
  await expect(page.locator('.chart-bar')).toHaveCount(4);
  await expect(page.locator('.chart-connector')).toHaveCount(3);
  await expect(page.locator('.waterfall')).toContainText('−10 pp');
  await expect(page.locator('.waterfall')).toContainText('−9 pp');
  await expect(page.locator('.chart-note')).toContainText('31% (intermediate)');
  await expect(page.locator('.source-counts')).toContainText('41 / 100 sessions');
  await expect(page.locator('.run-footer')).toContainText('4 model calls');
  await expect(page.getByRole('button',{name:'Run locally'})).toHaveCount(0);
  await page.getByRole('button',{name:'View source evidence'}).click();
  await expect(page.getByRole('tab',{name:'Evidence'})).toHaveAttribute('aria-selected','true');
  await expect(page.getByText('200 total · 200 in window')).toBeVisible();
  await page.getByText('Analyst — ok',{exact:true}).click();
  await expect(page.getByText('E08',{exact:true})).toBeVisible();
  await expect(page.locator('.claim-list')).toContainText('before.numerator');
});
test('all replay cases and modes render recorded status and counts; abstention hides metrics',async({page})=>{
  await page.goto('/');
  await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
  for(const mode of ['baseline','single','multi']){
    await selectMode(page,mode);
    for(const scenario of replay.scenarios){
      await selectCase(page,scenario);
      const run=replay.runs[mode][scenario.case_id];
      await expect(page.locator('.run-footer')).toContainText(run.telemetry.model_calls+' model calls');
      if(run.status==='verified'){
        const comparison=run.evidence.find(x=>x.kind==='comparison');
        await expect(page.locator('.source-counts')).toContainText(comparison.before.numerator+' / '+comparison.before.denominator+' sessions');
        await expect(page.locator('.source-counts')).toContainText(comparison.after.numerator+' / '+comparison.after.denominator+' sessions');
        await expect(page.locator('.cohort-table tbody tr')).toHaveCount(2);
      }else{
        await expect(page.getByRole('heading',{name:'Comparison withheld'})).toBeVisible();
        await expect(page.locator('.metric-line,.waterfall,.cohort-table')).toHaveCount(0);
      }
    }
  }
});
test('benchmark tab displays actual recorded tradeoff, keyboard tabs work',async({page})=>{
  await page.goto('/');
  await page.getByRole('tab',{name:'Overview'}).focus();
  await page.keyboard.press('End');
  await expect(page.getByRole('tab',{name:'Benchmark'})).toHaveAttribute('aria-selected','true');
  await expect(page.locator('.benchmark-table')).toContainText('8/12');
  await expect(page.locator('.benchmark-table')).toContainText('12/12');
  await expect(page.locator('.benchmark-table')).toContainText('48');
  await expect(page.getByText('Published numeric accuracy did not improve.',{exact:false})).toBeVisible();
  await page.keyboard.press('Home');
  await expect(page.getByRole('tab',{name:'Overview'})).toHaveAttribute('aria-selected','true');
});
test('all 36 combinations at 320px and 390px have no horizontal overflow; mobile controls are usable',async({page})=>{
  for(const width of [320,390]){
    await page.setViewportSize({width,height:844});
    await page.goto('/');
    await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
    for(const mode of ['baseline','single','multi']){
      await selectMode(page,mode);
      for(const scenario of replay.scenarios){
        await page.getByRole('combobox',{name:'Case'}).selectOption(scenario.case_id);
        expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
      }
    }
    await page.getByRole('combobox',{name:'Case'}).selectOption('v2-05');
    await page.getByRole('tab',{name:'Evidence'}).click();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
    await page.getByRole('tab',{name:'Benchmark'}).click();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
  }
});
test('explicit local capability detection, live execution, replay switch',async({page})=>{
  const recorded=replay.runs.multi['v2-05'];
  await page.route('**/api/scenarios',route=>route.fulfill({json:{local_available:true,scenarios:replay.scenarios,modes:['baseline','single','multi']}}));
  await page.route('**/api/run',route=>{
    expect(route.request().postDataJSON()).toEqual({case_id:'v2-05',mode:'multi'});
    return route.fulfill({json:{...recorded,execution:'local_live'}});
  });
  await page.goto('/');
  await page.getByRole('button',{name:'Run locally'}).click();
  await expect(page.getByText('Local run',{exact:true})).toBeVisible();
  await expect(page.locator('.run-footer')).toContainText('Local synthetic execution');
  await page.getByRole('button',{name:'Recorded replay'}).click();
  await expect(page.getByText('Recorded demo',{exact:true})).toBeVisible();
});
test('failed local run preserves recorded report',async({page})=>{
  await page.route('**/api/scenarios',route=>route.fulfill({json:{local_available:true,scenarios:replay.scenarios,modes:['baseline','single','multi']}}));
  await page.route('**/api/run',route=>route.fulfill({status:500,json:{error:'investigation_failed'}}));
  await page.goto('/');
  await page.getByRole('button',{name:'Run locally'}).click();
  await expect(page.getByRole('alert')).toContainText('Local run did not complete');
  await expect(page.getByText('Recorded demo',{exact:true})).toBeVisible();
  await expect(page.locator('.delta')).toHaveText('−19 pp');
});
test('missing replay displays a failure, not fabricated demo values',async({page})=>{
  await page.route('**/replay.json',route=>route.fulfill({status:404}));
  await page.goto('/');
  await expect(page.getByRole('alert')).toContainText('could not be loaded');
  await expect(page.locator('.metric-line,.waterfall,.cohort-table')).toHaveCount(0);
});
