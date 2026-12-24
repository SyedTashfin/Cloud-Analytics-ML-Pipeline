import {test,expect} from '@playwright/test';
import {readFileSync} from 'node:fs';
import {checkReportBytes} from '../src/report-integrity.js';

const root=new URL('../../reports/investigation/handoff-2026-12-24/',import.meta.url);
const fixture=(state,file)=>readFileSync(new URL(state+'/'+file,root));
const rawBytes=readFileSync(new URL('../../reports/investigation/mcp-model-smoke-2026-12-24/raw.json',import.meta.url));
const raw=JSON.parse(rawBytes);
const oldCase=id=>raw.cases.find(c=>c.case_id===id);
const receipt=state=>JSON.parse(fixture(state,'receipt.json'));
const pack=state=>JSON.parse(fixture(state,'pack.json'));
const answer=id=>JSON.parse(oldCase(id).final_response);
const signedPp=n=>(n<0?'−':n>0?'+':'')+String(Math.round(Math.abs(n)*100)/100);

async function expectDownload(page,link,bytes){
 const [d]=await Promise.all([page.waitForEvent('download'),page.locator(link).click()]);
 expect(readFileSync(await d.path())).toEqual(bytes);
}
async function inspect(page,state,id){
 const historic=answer(id);
 await expect(page.locator('#historic-numbers')).toHaveText(historic.before_numerator+'/'+historic.before_denominator+'→'+historic.after_numerator+'/'+historic.after_denominator);
 await page.getByText('Inspect original JSON answer',{exact:true}).click();
 await expect(page.locator('#historic-json')).toHaveText(oldCase(id).final_response);
 await page.getByText('Inspect exact saved report',{exact:true}).click();
 expect(await page.locator('#verified-report').textContent()).toEqual(fixture(state,'report.md').toString('utf8'));
 await expect(page.locator('#receipt-digest')).toHaveText(receipt(state).report_sha256);
 await expect(page.locator('#receipt-calls')).toHaveText(String(receipt(state).model_calls));
 await expect(page.locator('#receipt-grade')).toHaveText(receipt(state).verification_grade);
 await expect(page.locator('#check-result')).toHaveText('Not checked in this browser');
 await page.getByRole('button',{name:'Check report bytes'}).click();
 await expect(page.locator('#check-result')).toHaveText('Report bytes match receipt SHA-256.');
 await expectDownload(page,'#download-report',fixture(state,'report.md'));
 await expectDownload(page,'#download-receipt',fixture(state,'receipt.json'));
 await expectDownload(page,'#download-pack',fixture(state,'pack.json'));
}
test('landing links to actual recorded failure; both outcomes reproduce exact saved artifacts',async({page})=>{
 const requests=[],errors=[];
 page.on('request',r=>requests.push(r.url()));
 page.on('pageerror',e=>errors.push(e.message));
 await page.goto('/');
 await page.getByRole('link',{name:'Compare actual outcomes'}).click();
 await expect(page).toHaveURL(/handoff\.html$/);
 await expect(page.getByRole('heading',{name:"When AI fills in the blanks, don't publish the numbers."})).toBeVisible();
 await expect(page.getByRole('radio',{name:'Invalid data',exact:true})).toBeChecked();
 await expect(page.locator('#historic-explanation')).toContainText('These numbers were invented.');
 await expect(page.locator('#tool-status')).toHaveText('Comparison withheld');
 await expect(page.locator('#verified-output')).toContainText('No conversion figures published');
 await expect(page.locator('#verified-output')).toContainText('duplicate_session');
 await expect(page.locator('#verified-output .number-pair')).toHaveCount(0);
 await expect(page.locator('#receipt-status')).toHaveText(pack('withheld').result.status);
 await inspect(page,'withheld','duplicate-session');
 await page.getByRole('radio',{name:'Valid data',exact:true}).check();
 const c=pack('verified').result.evidence.find(e=>e.kind==='comparison');
 await expect(page.locator('#verified-output .number-pair')).toHaveText(c.before.numerator+'/'+c.before.denominator+'→'+c.after.numerator+'/'+c.after.denominator);
 await expect(page.locator('.verified-delta')).toContainText(Math.round(c.delta_pp)+' percentage points');
 await expect(page.locator('.verified-delta')).toContainText(signedPp(c.within_pp)+' within-daypart');
 await expect(page.locator('.verified-delta')).toContainText(signedPp(c.mix_pp)+' traffic mix');
 await expect(page.locator('#historic-explanation')).toContainText('rounding mismatch');
 await expect(page.locator('#receipt-status')).toHaveText(pack('verified').result.status);
 await inspect(page,'verified','conversion-decline');
 await expectDownload(page,'#download-raw',rawBytes);
 expect(errors).toEqual([]);
 expect(requests.some(url=>new URL(url).pathname.startsWith('/api/'))).toBe(false);
 expect(requests.filter(url=>url.startsWith('http')&&!url.startsWith('http://127.0.0.1:4176/'))).toEqual([]);
 await page.getByRole('link',{name:'Metric Evidence home'}).click();
 await expect(page.getByRole('heading',{name:'Conversion dropped. What changed?'})).toBeVisible();
});

test('recorded handoff responsive and keyboard-usable at desktop and mobile widths',async({page},testInfo)=>{
 for(const width of [1440,390,320]){
   await page.setViewportSize({width,height:900});
   await page.goto('/handoff.html');
   await expect(page.getByRole('heading',{name:"When AI fills in the blanks, don't publish the numbers."})).toBeVisible();
   expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
   await page.screenshot({path:testInfo.outputPath('handoff-invalid-'+width+'.png'),fullPage:true,animations:'disabled'});
   await page.keyboard.press('Tab');
   await expect(page.getByRole('link',{name:'Skip to demonstration'})).toBeFocused();
   await page.keyboard.press('Enter');
   await expect(page.getByRole('main')).toBeFocused();
   await page.getByRole('radio',{name:'Invalid data',exact:true}).focus();
   await page.keyboard.press('ArrowRight');
   await expect(page.getByRole('radio',{name:'Valid data',exact:true})).toBeChecked();
   await expect(page.locator('#verified-output .number-pair')).toContainText('41/100');
   await page.screenshot({path:testInfo.outputPath('handoff-valid-'+width+'.png'),fullPage:true,animations:'disabled'});
   expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
   await page.getByText('Inspect exact saved report',{exact:true}).click();
   expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
 }
});

test('byte verifier accepts exactly the archived report and rejects a one-byte mutation',async()=>{
 for(const state of ['verified','withheld']){
   const text=fixture(state,'report.md').toString('utf8'), expected=receipt(state).report_sha256;
   expect(await checkReportBytes(text,expected)).toBe(true);
   expect(await checkReportBytes(text+' ',expected)).toBe(false);
 }
});
