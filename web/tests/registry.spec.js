import {test,expect} from '@playwright/test';
import {readFileSync} from 'node:fs';
const verifiedRaw=readFileSync(new URL('./fixtures/registry-conversion-decline.json',import.meta.url));
const verified=JSON.parse(verifiedRaw.toString('utf8'));
const withheldRaw=readFileSync(new URL('./fixtures/registry-duplicate-session.json',import.meta.url));
const withheld=JSON.parse(withheldRaw.toString('utf8'));
const localDefinition={id:'approved-local-session-comparison',metric:'session_conversion_daypart_v1',source:'local_session_features',periods:verified.result.periods};
const entries=[verified.definition,withheld.definition,localDefinition];
const origin='http://127.0.0.1:4176';
async function setup(page,{respond}={}){
 let requests=[];
 await page.route('**/api/registry',route=>route.fulfill({json:{local_available:true,investigations:entries}}));
 await page.route('**/api/registered-investigation',route=>{
   expect(route.request().method()).toBe('POST');
   const payload=route.request().postDataJSON();requests.push(payload);
   expect(Object.keys(payload)).toEqual(['investigation_id']);
   if(respond)return respond(route,payload);
   return route.fulfill({body:payload.investigation_id===verified.definition.id?verifiedRaw:withheldRaw,contentType:'application/json'});
 });
 await page.goto('/workbench.html');
 await expect(page.getByRole('button',{name:'Saved investigations'})).toBeVisible();
 return requests;
}
async function overflow(page,width){
 const diagnostic=await page.evaluate(()=>({width:document.documentElement.scrollWidth,nodes:[...document.querySelectorAll('body *')].filter(e=>e.getBoundingClientRect().right>innerWidth+1&&e.getBoundingClientRect().width>0).slice(0,8).map(e=>[e.tagName,e.className,e.textContent?.slice(0,35)])}));
 expect(diagnostic.width,JSON.stringify(diagnostic.nodes)).toBe(width);
}
test('saved workspace is opt-in; verified pack renders actual metrics and exact browser download',async({page})=>{
 const requests=await setup(page);
 await expect(page.getByText('Recorded demo',{exact:true})).toBeVisible();
 expect(requests).toEqual([]);
 await page.getByRole('button',{name:'Saved investigations'}).click();
 await expect(page.getByText('Ready to investigate',{exact:true})).toBeVisible();
 await expect(page.getByText('Local-only workspace.',{exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'Download JSON'})).toHaveCount(0);
 await expect(page.getByRole('group',{name:'Investigation mode'})).toHaveCount(0);
 expect(requests).toEqual([]);
 await page.getByRole('button',{name:'Run investigation'}).click();
 await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
 expect(requests).toEqual([{investigation_id:'conversion-decline'}]);
 await expect(page.locator('.metric').first()).toHaveText('41%');
 await expect(page.locator('.metric').nth(1)).toHaveText('22%');
 await expect(page.locator('.delta')).toHaveText('−19 pp');
 await expect(page.getByText(verified.pack_sha256,{exact:true})).toBeVisible();
 await page.getByRole('tab',{name:'Evidence'}).click();
 await expect(page.getByText(verified.snapshot.selected_input_sha256,{exact:true})).toBeVisible();
 await expect(page.getByText(verified.definition_sha256,{exact:true})).toBeVisible();
 await expect(page.getByText('No model was called.',{exact:false})).toBeVisible();
 const downloaded=page.waitForEvent('download');
 await page.getByRole('button',{name:'Download JSON'}).click();
 const file=await downloaded;
 expect(file.suggestedFilename()).toBe('conversion-decline-evidence-pack.json');
 const bytes=readFileSync(await file.path());
 expect(bytes.equals(verifiedRaw)).toBe(true);
 expect(bytes.toString('utf8')).toMatch(/"value": -10\.0/);
 expect(JSON.parse(bytes.toString('utf8'))).toEqual(verified);
 await page.getByRole('button',{name:'Recorded demo'}).click();
 await expect(page.getByRole('button',{name:'Specialist pair'})).toBeVisible();
 expect(requests).toHaveLength(1);
});

test('changing saved definition clears previous metrics and no auto-run; abstained pack hides verified metrics',async({page})=>{
 const requests=await setup(page);
 await page.getByRole('button',{name:'Saved investigations'}).click();
 await page.getByRole('button',{name:'Run investigation'}).click();
 await expect(page.locator('.delta')).toHaveText('−19 pp');
 await page.getByRole('button',{name:'Duplicate session Synthetic fixture'}).click();
 await expect(page.getByText('Ready to investigate',{exact:true})).toBeVisible();
 await expect(page.locator('.metric-line,.waterfall,.cohort-table')).toHaveCount(0);
 await expect(page.getByRole('button',{name:'Download JSON'})).toHaveCount(0);
 expect(requests).toHaveLength(1);
 await page.getByRole('button',{name:'Run investigation'}).click();
 await expect(page.getByRole('heading',{name:'Comparison withheld'})).toBeVisible();
 await expect(page.getByText('Duplicate session identifiers',{exact:true})).toBeVisible();
 await expect(page.locator('.metric-line,.waterfall,.cohort-table')).toHaveCount(0);
 await expect(page.getByText(withheld.pack_sha256,{exact:true})).toBeVisible();
 expect(requests).toEqual([{investigation_id:'conversion-decline'},{investigation_id:'duplicate-session'}]);
 await page.getByRole('button',{name:'Approved local session comparison Local session features'}).click();
 await expect(page.getByText('Local session features',{exact:true}).last()).toBeVisible();
 await expect(page.getByText('18–24 Apr, 2026',{exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'Download JSON'})).toHaveCount(0);
 expect(requests).toHaveLength(2);
});

test('failure or mismatched response clears old result and blocks export',async({page})=>{
 let attempt=0;
 const requests=await setup(page,{respond:route=>{
   attempt++;
   if(attempt===1)return route.fulfill({body:verifiedRaw,contentType:'application/json'});
   if(attempt===2)return route.fulfill({status:500,json:{error:'safe_failure'}});
   return route.fulfill({body:withheldRaw,contentType:'application/json'});
 }});
 await page.getByRole('button',{name:'Saved investigations'}).click();
 await page.getByRole('button',{name:'Run investigation'}).click();
 await expect(page.locator('.delta')).toHaveText('−19 pp');
 await page.getByRole('button',{name:'Run investigation'}).click();
 await expect(page.getByRole('alert')).toContainText('No evidence pack was returned');
 await expect(page.locator('.metric-line,.waterfall,.cohort-table')).toHaveCount(0);
 await expect(page.getByRole('button',{name:'Download JSON'})).toHaveCount(0);
 await page.getByRole('button',{name:'Run investigation'}).click();
 await expect(page.getByRole('alert')).toContainText('unexpected evidence pack');
 await expect(page.getByRole('button',{name:'Download JSON'})).toHaveCount(0);
 expect(requests).toHaveLength(3);
});

test('public static host does not attempt registry discovery or show registry controls',async({page})=>{
 const requests=[];
 page.on('request',req=>requests.push(req.url()));
 await page.route('http://metric-evidence.test/**',async route=>{
   const url=new URL(route.request().url());
   if(url.pathname.startsWith('/api/'))return route.fulfill({json:{local_available:true,investigations:entries}});
   const response=await route.fetch({url:origin+url.pathname});
   return route.fulfill({response});
 });
 await page.goto('http://metric-evidence.test/workbench.html');
 await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
 await expect(page.getByRole('button',{name:'Saved investigations'})).toHaveCount(0);
 expect(requests.some(url=>url.includes('/api/'))).toBe(false);
 await page.getByRole('link',{name:'Metric Evidence home'}).click();
 await expect(page.getByRole('heading',{name:'Conversion dropped. What changed?'})).toBeVisible();
 expect(requests.some(url=>url.includes('/api/'))).toBe(false);
});

test('saved workspace at 320px and 390px stays within viewport with wide fonts',async({page})=>{
 for(const width of [320,390]){
   await page.setViewportSize({width,height:844});
   await setup(page);
   await page.addStyleTag({content:'html, body {font-family: Verdana, Arial, sans-serif !important;} button,select {font-family: Verdana, Arial, sans-serif !important;}'});
   await overflow(page,width);
   await page.getByRole('button',{name:'Saved investigations'}).click();
   await expect(page.getByText('Ready to investigate',{exact:true})).toBeVisible();
   await overflow(page,width);
   await page.getByRole('button',{name:'Run investigation'}).click();
   await expect(page.locator('.delta')).toHaveText('−19 pp');
   await overflow(page,width);
   await page.getByRole('tab',{name:'Evidence'}).click();
   await expect(page.getByText(verified.snapshot.selected_input_sha256,{exact:true})).toBeVisible();
   await overflow(page,width);
   await page.getByRole('combobox',{name:'Saved investigation'}).selectOption(withheld.definition.id);
   await page.getByRole('button',{name:'Run investigation'}).click();
   await expect(page.getByRole('heading',{name:'Comparison withheld'})).toBeVisible();
   await overflow(page,width);
   await page.getByRole('combobox',{name:'Saved investigation'}).selectOption(localDefinition.id);
   await expect(page.getByText('Ready to investigate',{exact:true})).toBeVisible();
   await overflow(page,width);
   await page.unrouteAll();
 }
});

test('malformed response with raw rows cannot be exported or rendered',async({page})=>{
 await setup(page,{respond:route=>route.fulfill({json:{...verified,rows:[{session_id:'private-row'}]}})});
 await page.getByRole('button',{name:'Saved investigations'}).click();
 await page.getByRole('button',{name:'Run investigation'}).click();
 await expect(page.getByRole('alert')).toContainText('unexpected evidence pack');
 await expect(page.getByRole('button',{name:'Download JSON'})).toHaveCount(0);
 await expect(page.getByText('private-row',{exact:false})).toHaveCount(0);
});

test('duplicate JSON keys and oversized raw responses cannot be exported',async({page})=>{
 let attempt=0;
 const raw=verifiedRaw.toString('utf8');
 // This deliberately parses to the valid object under JSON.parse; the raw
 // response still contains a hidden duplicate field that must not export.
 const duplicate=raw.replace('{','{"\\u0072esult":{"rows":[{"session_id":"hidden-private-row"}]},');
 expect(JSON.parse(duplicate)).toEqual(verified);
 const oversized=raw+' '.repeat(64*1024);
 await setup(page,{respond:route=>route.fulfill({body:++attempt===1?duplicate:oversized,contentType:'application/json'})});
 await page.getByRole('button',{name:'Saved investigations'}).click();
 for(let i=0;i<2;i++){
   await page.getByRole('button',{name:'Run investigation'}).click();
   await expect(page.getByRole('alert')).toContainText('unexpected evidence pack');
   await expect(page.getByRole('button',{name:'Download JSON'})).toHaveCount(0);
   await expect(page.locator('.metric-line,.waterfall,.cohort-table')).toHaveCount(0);
 }
});
