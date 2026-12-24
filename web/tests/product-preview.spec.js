import {test, expect} from '@playwright/test';

test('shared product navigation preserves a real investigation and handoff',async({page}, testInfo)=>{
 for(const width of [1440,390,320]){
   await page.setViewportSize({width,height:900});
   await page.goto('/');
   const nav=page.getByRole('navigation',{name:'Main navigation'});
   await expect(nav.getByRole('link',{name:'Overview'})).toHaveAttribute('aria-current','page');
   await nav.getByRole('link',{name:'Investigations'}).click();
   await expect(page.getByRole('heading',{name:'Conversion change'})).toBeVisible();
   await expect(page.locator('.delta')).toHaveText('−19 pp');
   await expect(nav.getByRole('link',{name:'Investigations'})).toHaveAttribute('aria-current','page');
   expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
   await page.screenshot({path:testInfo.outputPath('workbench-overview-'+width+'.png'),fullPage:true,animations:'disabled'});
   if(width===1440)await page.getByRole('button',{name:'Duplicate session',exact:true}).click();
   else await page.getByRole('combobox',{name:'Case'}).selectOption('v2-10');
   await expect(page.getByRole('heading',{name:'Comparison withheld'})).toBeVisible();
   await expect(page.locator('.waterfall,.metric-line')).toHaveCount(0);
   expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width);
   await page.screenshot({path:testInfo.outputPath('workbench-withheld-'+width+'.png'),fullPage:true,animations:'disabled'});
   await nav.getByRole('link',{name:'Agent handoff'}).click();
   await expect(page.getByRole('heading',{name:"When AI fills in the blanks, don't publish the numbers."})).toBeVisible();
   await expect(nav.getByRole('link',{name:'Agent handoff'})).toHaveAttribute('aria-current','page');
   await nav.getByRole('link',{name:'Overview'}).click();
   await expect(page.getByRole('heading',{name:'Conversion dropped. What changed?'})).toBeVisible();
 }
});
