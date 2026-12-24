import {test,expect} from '@playwright/test';
import {readFileSync} from 'node:fs';
const replay=JSON.parse(readFileSync(new URL('../public/replay.json',import.meta.url),'utf8'));
const verifiedRaw=readFileSync(new URL('./fixtures/registry-conversion-decline.json',import.meta.url));
const withheldRaw=readFileSync(new URL('./fixtures/registry-duplicate-session.json',import.meta.url));
const verified=JSON.parse(verifiedRaw),withheld=JSON.parse(withheldRaw);
const labels=['Stable conversion','Cohort reversal','Offsetting effects','Conversion improvement','Conversion decline','Zero conversion','Traffic-mix decline','Minimum sample','Missing after period','Duplicate session','Purchase count mismatch','Outside date windows'];
const modeLabel={baseline:'Baseline',single:'Single analyst',multi:'Specialist pair'};

// Scoped WCAG AA text contrast check: visible direct text on computed opaque
// backgrounds, excluding disabled controls and visually hidden status regions.
// This is a regression guard, not a full accessibility conformance audit.
async function textContrast(page,context){
 const failures=await page.evaluate(()=>{
   const luminance=rgb=>rgb.slice(0,3).map(v=>{const s=v/255;return s<=.04045?s/12.92:((s+.055)/1.055)**2.4}).reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
   const parse=s=>s.match(/[\d.]+/g)?.map(Number);
   function background(el){
     for(let current=el;current;current=current.parentElement){
       const color=getComputedStyle(current).backgroundColor,rgba=parse(color);
       if(rgba?.length>=3&&(rgba.length===3||rgba[3]===1))return rgba;
     }
     return [255,255,255];
   }
   const out=[];
   for(const el of document.querySelectorAll('body *')){
     if(el.closest('.sr-only,.skip-link,[hidden],button:disabled,select:disabled')||el.tagName==='OPTION'||el instanceof SVGElement)continue;
     if(![...el.childNodes].some(n=>n.nodeType===Node.TEXT_NODE&&n.textContent.trim()))continue;
     const r=el.getBoundingClientRect(),style=getComputedStyle(el);
     if(!r.width||!r.height||style.visibility!=='visible'||style.display==='none')continue;
     const fore=parse(style.color);if(!fore||fore.length<3)continue;
     const f=luminance(fore),b=luminance(background(el)),ratio=(Math.max(f,b)+.05)/(Math.min(f,b)+.05);
     if(ratio<4.5-1e-6)out.push({text:el.textContent.trim().slice(0,55),class:el.className,color:style.color,background:background(el),ratio:Math.round(ratio*100)/100});
   }
   return out;
 });
 expect(failures,context+' '+JSON.stringify(failures)).toEqual([]);
}
async function targetSizes(page){
 const small=await page.evaluate(()=>[...document.querySelectorAll('button:not(:disabled),select:not(:disabled),a:not(.skip-link),summary')].flatMap(el=>{
  const r=el.getBoundingClientRect();return r.width&&r.height&&(r.width<24||r.height<24)?[{text:el.textContent.trim().slice(0,55),width:r.width,height:r.height}]:[];
 }));
 expect(small,JSON.stringify(small)).toEqual([]);
}
test('visible report text meets 4.5:1 across all replay cases and modes at desktop and mobile',async({page})=>{
 for(const width of [1440,390,320]){
   await page.setViewportSize({width,height:900});
   await page.goto('/workbench.html');
   await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
   for(const mode of ['baseline','single','multi']){
     await page.getByRole('button',{name:modeLabel[mode],exact:true}).click();
     for(const scenario of replay.scenarios){
       if(width>760)await page.getByRole('button',{name:labels[replay.scenarios.indexOf(scenario)],exact:true}).click();
       else await page.getByRole('combobox',{name:'Case'}).selectOption(scenario.case_id);
       await textContrast(page,width+' '+mode+' '+scenario.case_id);
       expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
     }
   }
   if(width>760)await page.getByRole('button',{name:'Conversion decline',exact:true}).click();
   else await page.getByRole('combobox',{name:'Case'}).selectOption('v2-05');
   await page.getByRole('tab',{name:'Evidence'}).click();
   await textContrast(page,width+' Evidence');
   await page.getByRole('tab',{name:'Benchmark'}).click();
   await textContrast(page,width+' Benchmark');
   await targetSizes(page);
 }
});
test('keyboard skip, scenario, mode, tabs and visible focus keep meaningful state',async({page})=>{
 await page.goto('/workbench.html');
 await expect(page.getByRole('heading',{name:'Conversion investigation'})).toBeVisible();
 expect(await page.getByRole('heading',{level:1}).count()).toBe(1);
 await page.keyboard.press('Tab');
 await expect(page.getByRole('link',{name:'Skip to investigation'})).toBeFocused();
 await expect(page.getByRole('link',{name:'Skip to investigation'})).toBeInViewport();
 await page.keyboard.press('Enter');
 await expect(page.getByRole('main')).toBeFocused();
 const scenario=page.getByRole('button',{name:'Duplicate session',exact:true});
 await scenario.focus();await page.keyboard.press('Enter');
 await expect(scenario).toHaveAttribute('aria-current','true');
 await expect(page.locator('.sr-only[role="status"]')).toContainText('Comparison withheld');
 const mode=page.getByRole('button',{name:'Single analyst'});
 await mode.focus();await page.keyboard.press('Space');
 await expect(mode).toHaveAttribute('aria-pressed','true');
 expect(await mode.evaluate(el=>getComputedStyle(el).outlineStyle)).toBe('solid');
 // A selected control's focus indicator must contrast with its own fill,
 // rather than depend on the palette used by a previous theme.
 const focusContrast=await mode.evaluate(el=>{
   const style=getComputedStyle(el);
   const luminance=color=>color.match(/[\d.]+/g).map(Number).slice(0,3)
     .map(v=>{const s=v/255;return s<=.04045?s/12.92:((s+.055)/1.055)**2.4})
     .reduce((a,v,i)=>a+v*[.2126,.7152,.0722][i],0);
   const outline=luminance(style.outlineColor),fill=luminance(style.backgroundColor);
   return (Math.max(outline,fill)+.05)/(Math.min(outline,fill)+.05);
 });
 expect(focusContrast).toBeGreaterThanOrEqual(3);
 await page.getByRole('tab',{name:'Overview'}).focus();await page.keyboard.press('ArrowRight');
 await expect(page.getByRole('tab',{name:'Evidence'})).toBeFocused();
 await expect(page.getByRole('tabpanel',{name:'Evidence'})).toBeVisible();
 await page.keyboard.press('End');
 await expect(page.getByRole('tab',{name:'Benchmark'})).toBeFocused();
 for(const tab of await page.getByRole('tab').all()){
   const controls=await tab.getAttribute('aria-controls');
   expect(await page.locator('#'+controls).count()).toBe(1);
 }
 await page.keyboard.press('Tab');
 await expect(page.getByRole('tabpanel',{name:'Benchmark'})).toBeFocused();
 expect(await page.getByRole('tabpanel',{name:'Benchmark'}).evaluate(el=>getComputedStyle(el).outlineStyle)).toBe('solid');
});
test('mobile native case selection, touch sizes and reduced motion',async({page})=>{
 await page.setViewportSize({width:320,height:844});await page.emulateMedia({reducedMotion:'reduce'});await page.goto('/workbench.html');
 await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
 const select=page.getByRole('combobox',{name:'Case'});
 await select.focus();await expect(select).toBeFocused();await select.selectOption('v2-02');
 await expect(select).toHaveValue('v2-02');
 await expect(page.locator('.sr-only[role="status"]')).toContainText('Cohort reversal');
 await targetSizes(page);
 expect(await page.evaluate(()=>matchMedia('(prefers-reduced-motion: reduce)').matches)).toBe(true);
 expect(await page.evaluate(()=>getComputedStyle(document.documentElement).scrollBehavior)).toBe('auto');
});
test('local workspace keyboard focus, status/error semantics and contrast at narrow width',async({page})=>{
 await page.setViewportSize({width:320,height:844});
 await page.route('**/api/registry',r=>r.fulfill({json:{local_available:true,investigations:[verified.definition,withheld.definition]}}));
 let pending;
 await page.route('**/api/registered-investigation',async r=>{
   const id=r.request().postDataJSON().investigation_id;
   if(id===withheld.definition.id)return r.fulfill({status:500,json:{error:'safe_failure'}});
   await new Promise(resolve=>{pending=resolve});return r.fulfill({body:verifiedRaw,contentType:'application/json'});
 });
 await page.goto('/workbench.html');
 const enter=page.getByRole('button',{name:'Saved investigations'});await enter.focus();await page.keyboard.press('Enter');
 await expect(page.getByRole('main')).toBeFocused();
 await targetSizes(page);await textContrast(page,'registry ready');
 await page.getByRole('button',{name:'Run investigation'}).click();
 await expect(page.getByText('Running the selected approved investigation locally.',{exact:false})).toHaveAttribute('role','status');
 await expect.poll(()=>typeof pending).toBe('function');
 pending();
 await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
 await expect(page.locator('.sr-only[role="status"]')).toContainText('41% before, 22% after');
 await textContrast(page,'registry verified');await targetSizes(page);
 await page.getByRole('tab',{name:'Evidence'}).click();await textContrast(page,'registry evidence');
 await page.getByRole('combobox',{name:'Saved investigation'}).selectOption(withheld.definition.id);
 await page.getByRole('button',{name:'Run investigation'}).click();
 await expect(page.getByRole('alert')).toContainText('No evidence pack was returned');
 await page.getByRole('button',{name:'Recorded demo'}).click();
 await expect(page.getByRole('button',{name:'Saved investigations'})).toBeFocused();
});

test('public overview and handoff remain readable in the selected palette',async({page})=>{
 for(const width of [1440,390,320]){
   await page.setViewportSize({width,height:900});
   await page.goto('/');
   await textContrast(page,width+' product overview');
   await page.goto('/handoff.html');
   await textContrast(page,width+' invalid handoff');
   await page.getByRole('radio',{name:'Valid data',exact:true}).check();
   await expect(page.locator('#tool-status')).toHaveText('Comparison verified');
   await textContrast(page,width+' valid handoff');
 }
});
