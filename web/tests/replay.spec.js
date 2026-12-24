import { test, expect } from '@playwright/test';
import { readFileSync } from 'node:fs';
const replay=JSON.parse(readFileSync(new URL('../public/replay.json',import.meta.url),'utf8'));
const labels=['Stable conversion','Cohort reversal','Offsetting effects','Conversion improvement','Conversion decline','Zero conversion','Traffic-mix decline','Minimum sample','Missing after period','Duplicate session','Purchase count mismatch','Outside date windows'];
const modeLabel={baseline:'Baseline',single:'Single analyst',multi:'Specialist pair'};
async function expectNoOverflow(page,width,context){
  const diagnostics=await page.evaluate(()=>{
    const viewport=document.documentElement.clientWidth;
    const offending=[...document.querySelectorAll('body *')].filter(el=>{
      const r=el.getBoundingClientRect();return r.width>0&&(r.right>viewport+1||r.left< -1)&&!el.classList.contains('sr-only');
    }).slice(0,12).map(el=>({tag:el.tagName,className:typeof el.className==='string'?el.className:'svg',text:el.textContent?.slice(0,60),right:Math.round(el.getBoundingClientRect().right)}));
    return {width:document.documentElement.scrollWidth,offending};
  });
  expect(diagnostics.width,context+' '+JSON.stringify(diagnostics.offending)).toBe(width);
}
async function selectCase(page,scenario){const i=replay.scenarios.findIndex(x=>x.case_id===scenario.case_id);await page.getByRole('button',{name:labels[i],exact:true}).click();}
async function selectMode(page,mode){await page.getByRole('button',{name:modeLabel[mode],exact:true}).click();}
test('default replay renders actual four-stage waterfall and source evidence',async({page})=>{
  await page.goto('/workbench.html');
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
  await expect(page.locator('.run-footer')).toContainText('0 model calls');
  await expect(page.getByRole('button',{name:'Baseline'})).toHaveAttribute('aria-pressed','true');
  await expect(page.getByRole('link',{name:'Run locally'})).toBeVisible();
  const [download]=await Promise.all([page.waitForEvent('download'),page.getByRole('link',{name:'Download sample pack (decline)'}).click()]);
  expect(download.suggestedFilename()).toBe('conversion-decline.evidence-pack.json');
  expect(readFileSync(await download.path())).toEqual(readFileSync(new URL('../../reports/evidence-packs/synthetic/conversion-decline.json',import.meta.url)));
  await selectMode(page,'multi');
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
  await page.goto('/workbench.html');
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
  await page.goto('/workbench.html');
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
    await page.goto('/workbench.html');
    await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
    for(const mode of ['baseline','single','multi']){
      await selectMode(page,mode);
      for(const scenario of replay.scenarios){
        await page.getByRole('combobox',{name:'Case'}).selectOption(scenario.case_id);
        await expectNoOverflow(page,width,mode+' '+scenario.case_id);
      }
    }
    await page.getByRole('combobox',{name:'Case'}).selectOption('v2-05');
    await page.getByRole('tab',{name:'Evidence'}).click();
    await expectNoOverflow(page,width,'mobile report tab');
    await page.getByRole('tab',{name:'Benchmark'}).click();
    await expectNoOverflow(page,width,'mobile report tab');
  }
});
test('explicit local capability detection, live execution, replay switch',async({page})=>{
  const recorded=replay.runs.multi['v2-05'];
  await page.route('**/api/scenarios',route=>route.fulfill({json:{local_available:true,scenarios:replay.scenarios,modes:['baseline','single','multi']}}));
  await page.route('**/api/run',route=>{
    expect(route.request().postDataJSON()).toEqual({case_id:'v2-05',mode:'multi'});
    return route.fulfill({json:{...recorded,execution:'local_live'}});
  });
  await page.goto('/workbench.html');
  await selectMode(page,'multi');
  await page.getByRole('button',{name:'Run locally'}).click();
  await expect(page.getByText('Local run',{exact:true})).toBeVisible();
  await expect(page.locator('.run-footer')).toContainText('Local synthetic execution');
  await page.getByRole('button',{name:'Recorded replay'}).click();
  await expect(page.getByText('Recorded demo',{exact:true})).toBeVisible();
});
test('failed local run preserves recorded report',async({page})=>{
  await page.route('**/api/scenarios',route=>route.fulfill({json:{local_available:true,scenarios:replay.scenarios,modes:['baseline','single','multi']}}));
  await page.route('**/api/run',route=>route.fulfill({status:500,json:{error:'investigation_failed'}}));
  await page.goto('/workbench.html');
  await page.getByRole('button',{name:'Run locally'}).click();
  await expect(page.getByRole('alert')).toContainText('Local run did not complete');
  await expect(page.getByText('Recorded demo',{exact:true})).toBeVisible();
  await expect(page.locator('.delta')).toHaveText('−19 pp');
});
test('missing replay displays a failure, not fabricated demo values',async({page})=>{
  await page.route('**/replay.json',route=>route.fulfill({status:404}));
  await page.goto('/workbench.html');
  await expect(page.getByRole('alert')).toContainText('could not be loaded');
  await expect(page.locator('.metric-line,.waterfall,.cohort-table')).toHaveCount(0);
});

test('narrow viewport tolerates wider system fallback fonts',async({page})=>{
  await page.setViewportSize({width:320,height:844});
  await page.goto('/workbench.html');
  await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
  await page.addStyleTag({content:'html, body {font-family: Verdana, Arial, sans-serif !important;} button,select {font-family: Verdana, Arial, sans-serif !important;}'});
  for(const selection of replay.scenarios){
    await page.getByRole('combobox',{name:'Case'}).selectOption(selection.case_id);
    await expectNoOverflow(page,320,'wide-font '+selection.case_id);
  }
  await page.getByRole('tab',{name:'Evidence'}).click();
  await expectNoOverflow(page,320,'wide-font Evidence');
  await page.getByRole('tab',{name:'Benchmark'}).click();
  await expectNoOverflow(page,320,'wide-font Benchmark');
});
