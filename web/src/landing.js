import packUrl from '../../reports/evidence-packs/synthetic/conversion-decline.json?url';
import raw from '../../reports/evidence-packs/synthetic/conversion-decline.json?raw';

document.getElementById('sample-pack').href=packUrl;

// The preview is a real rendering of the frozen pack, not a screenshot or
// fabricated dashboard. Keep the download bound to the exact same bytes.
const pack=JSON.parse(raw);
const c=pack.result.evidence.find(e=>e.kind==='comparison');
const pct=n=>Math.round(n*100)+'%';
const pp=n=>(n<0?'−':n>0?'+':'')+Math.abs(Math.round(n))+' pp';
const q=selector=>document.querySelector(selector);
const before=c.before.rate*100, after=c.after.rate*100, intermediate=before+c.within_pp;
const style=q('.waterfall').style;
const scale=n=>(n/50*100)+'%';
for(const [name,value] of Object.entries({start:before,intermediate,end:after,within:Math.abs(c.within_pp),mix:Math.abs(c.mix_pp)})){
  style.setProperty('--'+name,scale(value));
}
for(const [selector,rate] of [['.artifact-numbers strong:first-child',c.before.rate],['.artifact-numbers strong:last-child',c.after.rate]]){
  const unit=document.createElement('span');unit.textContent='%';
  q(selector).replaceChildren(String(Math.round(rate*100)),unit);
}
q('.artifact-change').textContent=pp(c.delta_pp);
q('.artifact-counts span:first-child').textContent=c.before.numerator+' of '+c.before.denominator+' sessions before';
q('.artifact-counts span:last-child').textContent=c.after.numerator+' of '+c.after.denominator+' after';
q('.label-start').textContent=pct(c.before.rate);
q('.label-within').textContent=pp(c.within_pp);
q('.label-mix').textContent=pp(c.mix_pp);
q('.label-end').textContent=pct(c.after.rate);
q('.waterfall').setAttribute('aria-label','Conversion changed from '+pct(c.before.rate)+' to '+pct(c.after.rate)+': '+pp(c.within_pp)+' within groups, '+pp(c.mix_pp)+' from traffic mix.');
const rows=c.cohorts.map(cohort=>{
  const tr=document.createElement('tr');
  const th=document.createElement('th');th.scope='row';th.textContent=cohort.cohort.toUpperCase();tr.append(th);
  for(const period of [cohort.before,cohort.after]){
    const td=document.createElement('td'),rate=document.createElement('strong'),count=document.createElement('small');
    rate.textContent=pct(period.rate);count.textContent=period.numerator+'/'+period.denominator;td.append(rate,count);tr.append(td);
  }
  return tr;
});
q('#preview-cohorts').replaceChildren(...rows);
