import {test, expect} from '@playwright/test';
import {readFileSync} from 'node:fs';

const local = process.env.METRIC_REAL_REGISTRY_URL;
const frozen = readFileSync(new URL('../../reports/evidence-packs/synthetic/conversion-decline.json', import.meta.url));

test('real registry HTTP browser roundtrip preserves the canonical pack bytes', async ({page}) => {
  test.skip(!local, 'Requires the explicit loopback registry server');
  const posts = [];
  page.on('request', request => {
    if (request.method() === 'POST') posts.push(request.postDataJSON());
  });
  await page.setViewportSize({width:390,height:844});
  await page.goto(local);
  await page.getByRole('button',{name:'Saved investigations'}).click();
  await expect(page.getByText('Ready to investigate',{exact:true})).toBeVisible();
  expect(posts).toEqual([]);
  await page.getByRole('button',{name:'Run investigation'}).click();
  await expect(page.locator('.delta')).toHaveText('−19 pp');
  const downloaded = page.waitForEvent('download');
  await page.getByRole('button',{name:'Download JSON'}).click();
  const file = await downloaded;
  const bytes = readFileSync(await file.path());
  // A parsed object equality test is insufficient: JS reserialization can turn
  // Python's 0.0 into 0 and invalidate its canonical pack fingerprint.
  expect(bytes.equals(frozen)).toBe(true);
  await page.getByRole('combobox',{name:'Saved investigation'}).selectOption('duplicate-session');
  await expect(page.getByText('Ready to investigate',{exact:true})).toBeVisible();
  expect(posts).toHaveLength(1);
  await page.getByRole('button',{name:'Run investigation'}).click();
  await expect(page.getByRole('heading',{name:'Comparison withheld'})).toBeVisible();
  await expect(page.locator('.metric-line,.waterfall,.cohort-table')).toHaveCount(0);
  expect(posts).toEqual([{investigation_id:'conversion-decline'},{investigation_id:'duplicate-session'}]);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(390);
});
