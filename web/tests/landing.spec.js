import {test, expect} from '@playwright/test';
import {readFileSync} from 'node:fs';

const sampleBytes=readFileSync(new URL('../../reports/evidence-packs/synthetic/conversion-decline.json',import.meta.url));
const sample=JSON.parse(sampleBytes);
const comparison=sample.result.evidence.find(e=>e.kind==='comparison');
const pct=n=>Math.round(n*100)+'%';
const pp=n=>'−'+Math.abs(Math.round(n))+' pp';

test('front door uses actual evidence, offers exact download and routes into real workbench',async({page})=>{
  const apiRequests=[];
  const errors=[];
  page.on('request',r=>{if(new URL(r.url()).pathname.startsWith('/api/'))apiRequests.push(r.url())});
  page.on('pageerror',e=>errors.push(e.message));
  await page.goto('/');
  await expect(page.getByRole('heading',{name:'Conversion dropped. What changed?'})).toBeVisible();
  await expect(page.locator('.artifact-numbers')).toHaveText(pct(comparison.before.rate)+'→'+pct(comparison.after.rate));
  await expect(page.locator('.artifact-change')).toHaveText(pp(comparison.delta_pp));
  await expect(page.locator('.chart')).toContainText(pp(comparison.within_pp));
  await expect(page.locator('.chart')).toContainText(pp(comparison.mix_pp));
  for(const cohort of comparison.cohorts){
    const row=page.locator('#preview-cohorts tr').filter({hasText:cohort.cohort.toUpperCase()});
    await expect(row).toContainText(cohort.before.numerator+'/'+cohort.before.denominator);
    await expect(row).toContainText(cohort.after.numerator+'/'+cohort.after.denominator);
  }
  await expect(page.locator('.evidence-artifact')).toContainText('Recorded synthetic example');
  const [download]=await Promise.all([page.waitForEvent('download'),page.getByRole('link',{name:'Download evidence'}).click()]);
  expect(readFileSync(await download.path())).toEqual(sampleBytes);
  expect(apiRequests).toEqual([]);
  await page.getByRole('link',{name:'Explore the demo'}).click();
  await expect(page).toHaveURL(/workbench\.html$/);
  await expect(page.getByRole('heading',{name:'Conversion investigation'})).toBeVisible();
  await expect(page.locator('.delta')).toHaveText(pp(comparison.delta_pp));
  await page.goBack();
  await page.getByRole('link',{name:'Try a failed quality check'}).click();
  await expect(page.getByRole('heading',{name:'Comparison withheld'})).toBeVisible();
  await expect(page.locator('.waterfall,.metric-line')).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('landing works at desktop/mobile widths, no clipping and accessible keyboard navigation',async({page},testInfo)=>{
  for(const width of [1440,768,390,320]){
    await page.setViewportSize({width,height:900});
    await page.goto('/');
    await expect(page.getByRole('heading',{level:1})).toBeVisible();
    await page.screenshot({path:testInfo.outputPath('landing-'+width+'.png'),fullPage:true,animations:'disabled'});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
    const small=await page.locator('a:not(.skip):visible').evaluateAll(nodes=>nodes.filter(el=>el.getBoundingClientRect().height<24&&el.getBoundingClientRect().width<24).map(el=>el.textContent));
    expect(small).toEqual([]);
    await page.keyboard.press('Tab');
    await expect(page.getByRole('link',{name:'Skip to content'})).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(page.getByRole('main')).toBeFocused();
  }
});
