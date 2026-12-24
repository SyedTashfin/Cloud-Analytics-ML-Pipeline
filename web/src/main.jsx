import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';
import samplePackUrl from '../../reports/evidence-packs/synthetic/conversion-decline.json?url';
import {registryDefinitions,readPackResponse,downloadPack} from './registry.js';

const modeText = { baseline:'Baseline', single:'Single analyst', multi:'Specialist pair' };
const caseText = {'v2-01':'Stable conversion','v2-02':'Cohort reversal','v2-03':'Offsetting effects','v2-04':'Conversion improvement','v2-05':'Conversion decline','v2-06':'Zero conversion','v2-07':'Traffic-mix decline','v2-08':'Minimum sample','v2-09':'Missing after period','v2-10':'Duplicate session','v2-11':'Purchase count mismatch','v2-12':'Outside date windows'};
const roleText = { analyst:'Analyst', verification:'Quality reviewer', single:'Single analyst' };
const reasonText = {
  invalid_data:'The dataset failed its quality checks.',
  insufficient_sessions:'One or more periods or cohorts have too few sessions to verify a comparison.',
  duplicate_session:'Duplicate session identifiers',
  purchase_label_mismatch:'Purchase labels disagree with purchase counts',
  outside_periods:'Session dates outside the declared windows',
  missing_rows:'Missing session rows',
  model_protocol_error:'The model response could not be verified.',
};
const pretty = v => String(v ?? 'Not reported').replaceAll('_',' ');
const reason = v => reasonText[v] || pretty(v);
const fmt = (n,decimals=1) => Number.isFinite(n)?new Intl.NumberFormat('en-GB',{maximumFractionDigits:decimals}).format(Math.abs(n)<1e-8?0:n):'—';
const pct = n => Number.isFinite(n)?fmt(n*100)+'%':'—';
const pp = (n,unit=true) => !Number.isFinite(n)?'—':(n< -1e-8?'−':n>1e-8?'+':'')+fmt(Math.abs(n))+(unit?' pp':'');
const tone = n=>n< -1e-8?'negative':n>1e-8?'positive':'';
const month = d=>new Date(d+'T00:00:00Z').toLocaleDateString('en-GB',{month:'short',timeZone:'UTC'});
function dateRange(pair,year=false){
  if(!pair?.length)return '—';
  const [a,b]=pair;
  const text=a.slice(0,7)===b.slice(0,7)?Number(a.slice(8))+'–'+Number(b.slice(8))+' '+month(b):Number(a.slice(8))+' '+month(a)+'–'+Number(b.slice(8))+' '+month(b);
  return text+(year?', '+b.slice(0,4):'');
}
function summaryText(c){
  const values=c.cohorts.map(x=>x.delta_pp);
  const overall=c.delta_pp< -1e-8?'Conversion fell.':c.delta_pp>1e-8?'Conversion rose.':'Overall conversion was unchanged.';
  const cohort=values.every(n=>n< -1e-8)?'Both AM and PM conversion rates fell':values.every(n=>n>1e-8)?'Both AM and PM conversion rates rose':values.every(n=>Math.abs(n)<1e-8)?'AM and PM conversion rates were unchanged':'AM and PM conversion rates changed unevenly';
  const mix=Math.abs(c.mix_pp)<1e-8?'differences in the share of AM versus PM sessions had no measured contribution.':'the shift in the share of AM versus PM sessions contributed '+pp(c.mix_pp)+'.';
  return overall+' '+cohort+'; '+mix;
}
function Icon({name,size=16}) {
  const paths={check:<path d="m5 9 3 3 7-7"/>,external:<><path d="M5 13 13 5M6 5h7v7"/></>,calendar:<><rect x="3" y="4" width="14" height="13" rx="2"/><path d="M6 2v4M14 2v4M3 8h14"/></>,chevron:<path d="m5 7 5 5 5-5"/>,warning:<><path d="M10 5v6M10 14v.1"/></>};
  return <svg width={size} height={size} viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>;
}
function Mark(){return <svg className="mark" width="25" height="25" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M2 3h4l6 7 6-7h4v18h-4V9l-6 7-6-7v12H2z" fill="#315d94"/><path d="m2 3 10 7v6L2 9z" fill="#7d9bb8"/></svg>}
function Brand(){const content=<><Mark/>Metric Evidence</>;return ['localhost','127.0.0.1','[::1]'].includes(location.hostname)?<div className="brand">{content}</div>:<a className="brand brand-link" href="./" aria-label="Metric Evidence home">{content}</a>}
function ProductNavigation(){return <nav className="product-nav" aria-label="Main navigation"><a href="./">Overview</a><a href="./workbench.html" aria-current="page">Investigations</a><a href="./handoff.html">Agent handoff</a></nav>}
function Waterfall({comparison:c}){
  const start=c.before.rate*100, next=start+c.within_pp, end=c.after.rate*100;
  const pts=[0,start,next,end];
  const range=Math.max(...pts)-Math.min(...pts);
  const step=Math.max(10, Math.ceil(range/5/10)*10);
  const lo=Math.min(0,Math.floor(Math.min(...pts)/step)*step);
  const hi=Math.max(step,Math.ceil(Math.max(...pts)/step)*step);
  const height=hi-lo;
  const y=v=>(v-lo)/height*100;
  const chart=[
    {label:'Before',low:0,high:start,finish:start,t:'total',value:fmt(start)+'%'},
    {label:'Within-cohort',low:Math.min(start,next),high:Math.max(start,next),finish:next,t:c.within_pp< -1e-8?'loss':c.within_pp>1e-8?'gain':'zero',value:pp(c.within_pp)},
    {label:'Traffic mix',low:Math.min(next,end),high:Math.max(next,end),finish:end,t:c.mix_pp< -1e-8?'loss':c.mix_pp>1e-8?'gain':'zero',value:pp(c.mix_pp)},
    {label:'After',low:0,high:end,finish:end,t:'total',value:fmt(end)+'%'},
  ];
  const ticks=Array.from({length:Math.round(height/step)+1},(_,i)=>lo+i*step);
  return <figure className="waterfall" aria-label={'Conversion change waterfall: before '+pct(c.before.rate)+', within cohort '+pp(c.within_pp)+', arithmetic intermediate '+fmt(next)+'%, traffic mix '+pp(c.mix_pp)+', after '+pct(c.after.rate)}>
    <div className="chart-grid" aria-hidden="true">
      {ticks.map(n=><div className={'grid-line'+(n===0?' zero-axis':'')} key={n} style={{bottom:y(n)+'%'}}><span>{n<0?'−':''}{fmt(Math.abs(n))}%</span></div>)}
      <div className="chart-columns">
        {chart.map((d,i)=> <div className="chart-column" key={d.label}>
          <div className={'chart-bar '+d.t} style={{bottom:y(d.low)+'%',height:Math.max(y(d.high)-y(d.low),0)+'%'}}/>
          <strong className={'chart-value '+d.t} style={{bottom:y(d.high)+'%'}}>{d.value}</strong>
          {i<3&&<div className="chart-connector" style={{bottom:y(d.finish)+'%'}}/>}
          <div className="chart-category">{d.label}</div>
        </div>)}
      </div>
    </div>
    <figcaption className="chart-note">Arithmetic bridge: {fmt(start)}% {c.within_pp< -1e-8?'−':'+'} {fmt(Math.abs(c.within_pp))} pp = {fmt(next)}% (intermediate); {c.mix_pp< -1e-8?'−':'+'} {fmt(Math.abs(c.mix_pp))} pp = {fmt(end)}%. Not an observed intermediate rate.</figcaption>
  </figure>;
}
function Overview({report,showEvidence}){
  const c=report.evidence.find(x=>x.kind==='comparison');
  const q=report.evidence.find(x=>x.kind==='quality');
  if(report.status!=='verified'||c?.status!=='verified')return <section className="panel refusal" aria-labelledby="refusal-title">
    <div className="refusal-icon"><Icon name="warning" size={22}/></div>
    <h2 id="refusal-title">Comparison withheld</h2>
    <p className="refusal-reason">{reason(report.reason||c?.reason)}</p>
    <p>No verified conversion rates or changes are published. The system stops at the evidence gate rather than filling gaps with a model estimate.</p>
    {Object.keys(q?.issues||{}).length>0&&<div className="findings"><h3>Data quality findings</h3>{Object.entries(q.issues).map(([k,v])=><div key={k}><span>{reason(k)}</span><strong>{v}</strong></div>)}</div>}
    {report.deterministic_gate_abstention&&<p>The deterministic gate blocked publication{report.execution==='recorded_replay'&&report.workers.length?' regardless of recorded model selections':''}.</p>}
    <button className="control" onClick={showEvidence}>Inspect evidence <Icon name="external"/></button>
  </section>;
  return <div className="overview">
    <section className="panel chart-panel" aria-label="Conversion change">
      <div className="panel-header"><div><h2>Conversion change</h2>
      <div className="metric-line"><span className="metric">{pct(c.before.rate)}</span><span className="metric-arrow">→</span><span className="metric">{pct(c.after.rate)}</span><span className={'delta '+tone(c.delta_pp)}>{pp(c.delta_pp)}</span></div></div>
      <div className="measure"><span className="swatch total"/> Conversion rate <span className="swatch loss"/> Decrease <span className="swatch gain"/> Increase</div></div>
      <div className="source-counts"><span>Before: {c.before.numerator} / {c.before.denominator} sessions</span><span>After: {c.after.numerator} / {c.after.denominator} sessions</span><span>{q.row_count} source rows</span></div>
      <Waterfall comparison={c}/>
    </section>
    <section className="panel table-panel"><div className="panel-header"><h2>Daypart breakdown</h2><span className="subtle">Converted / total sessions</span></div>
      <table className="cohort-table"><thead><tr><th scope="col">Daypart</th><th scope="col">Before <span>({dateRange(report.periods.before)})</span></th><th scope="col">After <span>({dateRange(report.periods.after)})</span></th><th scope="col">Change</th></tr></thead>
      <tbody>{c.cohorts.map(row=><tr key={row.cohort}><th scope="row">{row.cohort.toUpperCase()}</th><td><strong>{pct(row.before.rate)}</strong><small>{row.before.numerator}/{row.before.denominator}</small></td><td><strong>{pct(row.after.rate)}</strong><small>{row.after.numerator}/{row.after.denominator}</small></td><td className={tone(row.delta_pp)}>{pp(row.delta_pp)}</td></tr>)}</tbody></table>
    </section>
    <div className="interpretation"><strong>{summaryText(c)}</strong> The decomposition is arithmetic, not proof of cause. <button className="text-button" onClick={showEvidence}>View source evidence</button></div>
  </div>;
}
function Evidence({report}){
  const q=report.evidence.find(x=>x.kind==='quality');
  const verified=report.status==='verified';
  const traceLabel=w=>w.tool_trace?.length?[...new Set(w.tool_trace.map(t=>pretty(t.tool)))].join(', '):'No tool trace';
  return <div className="evidence-page">
    <section className="panel evidence-panel"><div className="panel-header"><h2>Evidence and run trace</h2><span className={'status '+(verified?'valid':'withheld')}>{verified?'Verified':'Withheld'}</span></div>
      <dl className="fact-grid"><div><dt>Source</dt><dd>Frozen synthetic v2 suite</dd></div><div><dt>Execution</dt><dd>{report.execution==='local_live'?'Local execution':'Recorded replay'}</dd></div><div><dt>Case</dt><dd>{report.case_id}</dd></div><div><dt>Runtime</dt><dd>{fmt(report.telemetry.wall_seconds,3)} s</dd></div><div><dt>Calls</dt><dd>{report.telemetry.model_calls}</dd></div><div><dt>Tokens</dt><dd>{report.telemetry.prompt_tokens??'—'} input / {report.telemetry.completion_tokens??'—'} output</dd></div><div><dt>Published claims</dt><dd>{pretty(report.published_claim_origin)}</dd></div><div><dt>Data quality</dt><dd>{q.valid?'Accepted':'Rejected'}</dd></div>
      {verified&&<div><dt>Source rows</dt><dd>{q.row_count} total · {q.in_window_count} in window</dd></div>}</dl>
      {report.trace_redacted&&<p role="note">Some trace metadata was withheld because it failed validation.</p>}
      {Object.keys(q.issues||{}).length>0&&<div className="findings"><h3>Quality findings</h3>{Object.entries(q.issues).map(([k,v])=><div key={k}><span>{reason(k)}</span><strong>{v}</strong></div>)}</div>}
    </section>
    <section className="panel evidence-panel"><div className="panel-header"><h2>Worker selections</h2><span className="subtle">{report.workers.length} workers</span></div>
      {!report.workers.length&&<p>No model workers were used.</p>}
      {report.workers.map(w=><details className="ledger" key={w.role}><summary><span>{roleText[w.role]||pretty(w.role)} — {pretty(w.status)}</span><span>{w.model_calls} calls · {traceLabel(w)}</span></summary>
        <p>Reason: {pretty(w.reason_code)}</p>
        <h3>Recorded tool trace</h3><ul>{(w.tool_trace||[]).map((t,i)=><li key={i}>{pretty(t.tool)} {t.alias&&<code>{t.alias}</code>}</li>)}</ul>
        <h3>Selected evidence IDs</h3><ul className="ids">{(w.selected_evidence_ids||[]).map(id=><li key={id}><code>{id}</code></li>)}</ul>{!w.selected_evidence_ids?.length&&<p>No evidence selected.</p>}
      </details>)}
    </section>
    <section className="panel evidence-panel"><div className="panel-header"><h2>Published evidence ledger ({report.claims.length})</h2></div>
      <p className="subtle">Numeric values are projected from the evidence tool, not generated by a model.</p>
      <ul className="claim-list">{report.claims.map((c,i)=><li key={i}><strong>{c.field}</strong><span>{typeof c.value==='number'?fmt(c.value,8):String(c.value)}</span><code>{c.evidence_id}</code></li>)}</ul>
    </section>
  </div>;
}
function Benchmark({replay}){
  return <div className="benchmark-page">
    <section className="panel benchmark-panel"><div className="panel-header"><h2>Benchmark results</h2><span className="subtle">12 frozen synthetic cases</span></div>
    <p>Recorded evaluation with <code>{replay.model_id}</code>. All three modes agreed with the deterministic reference.</p>
    <div className="benchmark-table-wrapper"><table className="benchmark-table"><thead><tr><th>Mode</th><th>Correct outcomes</th><th>Model selection</th><th>Model calls</th><th>Wall time</th></tr></thead><tbody>
      {['baseline','single','multi'].map(m=>{const x=replay.summary[m];return <tr key={m}><th scope="row">{modeText[m]}</th><td>{x.correct_outcomes}/{x.cases}</td><td>{x.model_selection?x.model_selection.correct_decision_and_selection_cases+'/'+x.cases:'—'}</td><td>{x.model_calls_total}</td><td>{fmt(x.wall_seconds_total,3)} s</td></tr>})}
    </tbody></table></div>
    <p>The specialist pair produced complete model selections more consistently than the single analyst, but made twice as many calls. Published numeric accuracy did not improve.</p>
    <a href="https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/tree/main/reports/investigation/v2" target="_blank" rel="noreferrer">Read the benchmark methodology and raw report <Icon name="external"/></a>
    <div className="benchmark-secondary"><a href="https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/tree/main/reports/evidence-packs/synthetic" target="_blank" rel="noreferrer">Inspect sample evidence packs <Icon name="external"/></a><span>·</span><a href="https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/blob/main/docs/local-evidence-packs.md" target="_blank" rel="noreferrer">Local integration guide <Icon name="external"/></a></div></section>
    <section className="panel benchmark-panel"><h2>Frozen report fingerprint</h2><code className="hash">{replay.report_sha256}</code></section>
  </div>;
}
const sourceLabel = src=>src==='synthetic'?'Synthetic fixture':'Local session features';
const investigationLabel = id=>id.charAt(0).toUpperCase()+id.slice(1).replaceAll('-',' ');
function RegistryEvidence({pack}){
  const report=pack.result,q=report.evidence[0];
  return <div className="evidence-page">
    <section className="panel evidence-panel"><div className="panel-header"><h2>Evidence pack</h2><span className={'status '+(report.status==='verified'?'valid':'withheld')}>{report.status==='verified'?'Verified report':'Report withheld'}</span></div>
      <dl className="fact-grid">
        <div><dt>Investigation</dt><dd>{pack.definition.id}</dd></div>
        <div><dt>Source</dt><dd>{sourceLabel(report.source)}</dd></div>
        <div><dt>Execution</dt><dd>Local deterministic comparison</dd></div>
        <div><dt>Metric</dt><dd>Session conversion by daypart</dd></div>
        <div><dt>Selected source rows</dt><dd>{pack.snapshot.row_count}</dd></div>
        <div><dt>Data quality</dt><dd>{q.valid?'Accepted':'Rejected'}</dd></div>
      </dl>
      {Object.keys(q.issues).length>0&&<div className="findings"><h3>Quality findings</h3>{Object.entries(q.issues).map(([k,v])=><div key={k}><span>{reason(k)}</span><strong>{v}</strong></div>)}</div>}
    </section>
    <section className="panel evidence-panel">
      <div className="panel-header"><h2>Pack fingerprints</h2><span className="subtle">SHA-256</span></div>
      <p className="subtle">The local runner validated the pack before returning it. Digests bind content for consistency checks; they do not prove source authenticity or guarantee a transactional snapshot.</p>
      <dl className="fingerprint-list">
        <div><dt>Selected input</dt><dd><code>{pack.snapshot.selected_input_sha256}</code></dd></div>
        <div><dt>Investigation definition</dt><dd><code>{pack.definition_sha256}</code></dd></div>
        <div><dt>Evidence pack</dt><dd><code>{pack.pack_sha256}</code></dd></div>
      </dl>
      <details className="ledger"><summary><span>Calculation provenance</span><span>Version {pack.calculation.version}</span></summary>
        <dl className="fingerprint-list">{Object.entries(pack.calculation.source_hashes).map(([name,digest])=><div key={name}><dt>{name}</dt><dd><code>{digest}</code></dd></div>)}</dl>
      </details>
      <p className="subtle">The browser displays the server's validation result. It does not independently recompute the source or verify these hashes.</p>
    </section>
    <section className="panel evidence-panel"><div className="panel-header"><h2>Published evidence ledger ({report.claims.length})</h2></div>
      <p className="subtle">These claims are deterministically derived from the validated aggregate evidence. No model was called.</p>
      <ul className="claim-list">{report.claims.map((c,i)=><li key={i}><strong>{c.field}</strong><span>{typeof c.value==='number'?fmt(c.value,8):String(c.value)}</span><code>{c.evidence_id}</code></li>)}</ul>
    </section>
  </div>;
}
function reportAnnouncement(report,label){
  if(!report)return '';
  const c=report.evidence.find(x=>x.kind==='comparison');
  if(report.status!=='verified'||c?.status!=='verified')return label+'. Comparison withheld. '+reason(report.reason||c?.reason);
  return label+'. Verified comparison: '+pct(c.before.rate)+' before, '+pct(c.after.rate)+' after, '+pp(c.delta_pp)+'.';
}
function SkipLink(){return <a className="skip-link" href="#main-content" onClick={e=>{e.preventDefault();document.getElementById('main-content')?.focus();}}>Skip to investigation</a>}
function RegistryWorkspace({definitions,replay,onBack}){
  const [selected,setSelected]=useState(definitions[0]?.id||''),[packEnvelope,setPackEnvelope]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[tab,setTab]=useState('Overview');
  const definition=definitions.find(d=>d.id===selected);
  const pack=packEnvelope?.pack??null;
  const tabRefs=useRef({});
  useEffect(()=>{document.getElementById('main-content')?.focus({preventScroll:true});},[]);
  const tabs=['Overview','Evidence'];
  const selectedPeriods=pack?.result.periods||definition?.periods||(definition?.source==='synthetic'?replay?.runs.baseline[definition.fixture_id]?.periods:null);
  const quality=pack?.result.evidence[0];
  function choose(id){setSelected(id);setPackEnvelope(null);setError('');setTab('Overview');}
  function selectTab(t,focus=false){setTab(t);if(focus)requestAnimationFrame(()=>tabRefs.current[t]?.focus());}
  function keyTab(e,t){if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;e.preventDefault();selectTab(e.key==='Home'?tabs[0]:e.key==='End'?tabs[1]:tabs[1-tabs.indexOf(t)],true);}
  async function run(){
    if(!definition||busy)return;
    setBusy(true);setPackEnvelope(null);setError('');setTab('Overview');
    try{
      const response=await fetch('/api/registered-investigation',{method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',body:JSON.stringify({investigation_id:definition.id})});
      if(!response.ok){setError(response.status===409?'Another local investigation is running. Please try again when it completes.':'The saved investigation could not complete. No evidence pack was returned.');return;}
      const data=await readPackResponse(response,definition);
      if(!data){setError('The local server returned an unexpected evidence pack. Nothing was displayed or exported.');return;}
      setPackEnvelope(data);
    }catch{setError('The saved investigation could not complete. Check the local server and try again.');}
    finally{setBusy(false);}
  }
  return <div className="app registry-app">
    <SkipLink/>
    <header className="top"><Brand/><span className="execution">Local workspace</span><button className="workspace-switch" onClick={onBack} disabled={busy}>Recorded demo <Icon name="external"/></button><a className="github" href="https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline" target="_blank" rel="noreferrer">GitHub <Icon name="external"/></a></header>
    <div className="workspace">
      <aside className="sidebar"><h2>Saved investigations</h2><p className="registry-side-note">Approved by the local operator</p><nav aria-label="Saved investigations" className="nav-section">{definitions.map(d=><button key={d.id} className={'case-button registry-item'+(selected===d.id?' selected':'')} aria-current={selected===d.id?'true':undefined} disabled={busy} onClick={()=>choose(d.id)}><span>{investigationLabel(d.id)}</span><small>{sourceLabel(d.source)}</small></button>)}</nav><div className="sidebar-footer">Local registry · Read-only</div></aside>
      <main className="main registry-main" id="main-content" tabIndex={-1}>
        <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">{reportAnnouncement(pack?.result,selected||'Saved investigation')}</p>
        <label className="mobile-case"><span className="sr-only">Saved investigation</span><select aria-label="Saved investigation" value={selected} disabled={busy||!definition} onChange={e=>choose(e.target.value)}>{definitions.length?definitions.map(d=><option key={d.id} value={d.id}>{investigationLabel(d.id)}</option>):<option value="">No approved investigations</option>}</select></label>
        <header className="page-heading registry-heading"><div><h1>{definition?investigationLabel(definition.id):'Saved investigations'}</h1><p>Session conversion by daypart · Deterministic investigation</p></div><div className="registry-actions"><button className="control primary" disabled={!definition||busy} onClick={run}>{busy?'Running…':'Run investigation'}</button>{pack&&<button className="control" onClick={()=>downloadPack(packEnvelope)}>Download JSON</button>}</div></header>
        <div className="registry-notice"><strong>Local-only workspace.</strong> The server reads only operator-approved definitions. No source rows are uploaded or displayed. Evidence packs contain aggregate counts that may still be sensitive; download deliberately.</div>
        {definition&&<div className="toolbar registry-toolbar">
          <div className="source-type"><span>Source</span><span className="source-label">{sourceLabel(definition.source)}{definition.fixture_id?' · '+definition.fixture_id:''}</span></div>
          {selectedPeriods?<div className="periods"><div><span>Before</span><span className="date-box"><Icon name="calendar"/>{dateRange(selectedPeriods.before,true)}</span></div><div><span>After</span><span className="date-box"><Icon name="calendar"/>{dateRange(selectedPeriods.after,true)}</span></div></div>:<span className="subtle">Date windows will appear in the evidence pack.</span>}
        </div>}
        <div className="tab-rail"><div className="tabs" role="tablist" aria-label="Saved investigation report">{tabs.map(t=><button key={t} id={'registry-tab-'+t} role="tab" ref={el=>tabRefs.current[t]=el} aria-selected={tab===t} aria-controls={'registry-panel-'+t} tabIndex={tab===t?0:-1} disabled={!pack&&t==='Evidence'} onClick={()=>selectTab(t)} onKeyDown={e=>{if(pack)keyTab(e,t)}}>{t}</button>)}</div>{quality&&<div className="quality-indicator"><span>Data quality</span><span className={'status '+(quality.valid?'valid':'withheld')}><Icon name={quality.valid?'check':'warning'}/>{quality.valid?'Valid':'Invalid'}</span></div>}</div>
        {tabs.filter(t=>t!==tab||!pack).map(t=><div hidden role="tabpanel" key={t} id={'registry-panel-'+t} aria-labelledby={'registry-tab-'+t}/>)}
        {error&&<div role="alert" className="error">{error}</div>}
        {busy&&<div role="status" className="run-status">Running the selected approved investigation locally. No previous results are shown while it runs.</div>}
        {pack?<div role="tabpanel" className="tab-content" aria-labelledby={'registry-tab-'+tab} id={'registry-panel-'+tab} tabIndex={0}>{tab==='Overview'?<><Overview report={pack.result} showEvidence={()=>selectTab('Evidence',true)}/><section className="panel registry-digest"><h2>Evidence pack fingerprint</h2><code>{pack.pack_sha256}</code><p className="subtle">Content consistency, not source authenticity. See Evidence for input and calculation fingerprints.</p></section></>:<RegistryEvidence pack={pack}/>}</div>:<section className="panel registry-ready" aria-live="polite">
          <h2>{busy?'Investigation in progress':definition?'Ready to investigate':'No approved investigations'}</h2><p>{busy?'The local server is calculating and validating this pack.':definition?'Run this saved definition to compare its two date windows. Nothing is read until you choose Run investigation.':'Ask the local operator to configure an approved registry, then restart the local server.'}</p><p className="subtle">No model calls are required. If source quality or sample size does not meet the verification rules, the comparison is withheld.</p>
        </section>}
        {pack&&<footer className="run-footer"><span>Local deterministic comparison · 0 model calls</span><span>{pack.result.status==='verified'?'Verified report':'Report withheld'} · {pack.definition.id}</span></footer>}
      </main>
    </div>
  </div>;
}
function App(){
 const [replay,setReplay]=useState(null),[error,setError]=useState(''),[caseId,setCaseId]=useState(()=>location.hash==='#duplicate-session'?'v2-10':'v2-05'),[mode,setMode]=useState('baseline'),[local,setLocal]=useState(false),[live,setLive]=useState(null),[busy,setBusy]=useState(false),[tab,setTab]=useState('Overview'),[registry,setRegistry]=useState(null),[workspace,setWorkspace]=useState('replay');
 const tabRefs=useRef({}),workspaceSwitchRef=useRef(null);
 useEffect(()=>{
  let cancelled=false;
  fetch(import.meta.env.BASE_URL+'replay.json',{cache:'no-cache'}).then(r=>{if(!r.ok)throw Error('Replay file unavailable');return r.json()}).then(d=>{if(!cancelled)setReplay(d)}).catch(()=>{if(!cancelled)setError('The recorded evidence could not be loaded. Please reload the page.')});
  if(['localhost','127.0.0.1','[::1]'].includes(location.hostname)){
    fetch('/api/scenarios',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(d=>{if(!cancelled&&d?.local_available===true&&Array.isArray(d.scenarios)&&Array.isArray(d.modes))setLocal(true)}).catch(()=>{});
    fetch('/api/registry',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(data=>{const definitions=registryDefinitions(data);if(!cancelled&&definitions!==null)setRegistry(definitions)}).catch(()=>{});
  }
  return()=>{cancelled=true};
 },[]);
 const report=live??replay?.runs?.[mode]?.[caseId];
 const quality=report?.evidence.find(x=>x.kind==='quality');
 const changeCase=v=>{setCaseId(v);setLive(null);setError('');setTab('Overview')};
 const changeMode=v=>{setMode(v);setLive(null);setError('');};
 const tabs=['Overview','Evidence','Benchmark'];
 function selectTab(t,focus=false){setTab(t);if(focus)requestAnimationFrame(()=>tabRefs.current[t]?.focus());}
 function tabKey(e,t){let i=tabs.indexOf(t);if(e.key==='ArrowRight')i=(i+1)%3;else if(e.key==='ArrowLeft')i=(i+2)%3;else if(e.key==='Home')i=0;else if(e.key==='End')i=2;else return;e.preventDefault();selectTab(tabs[i],true);}
 async function runLive(){
  setBusy(true);setError('');
  try{const r=await fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({case_id:caseId,mode})});if(!r.ok)throw Error('Run failed');const d=await r.json();if(d.execution!=='local_live'||d.case_id!==caseId||d.mode!==mode||!['verified','abstained'].includes(d.status))throw Error('Unexpected report');setLive(d);}
  catch{setError('Local run did not complete. The recorded report is still available.');}
  finally{setBusy(false);}
 }
 const scenarios=replay?.scenarios||[];
 const valid=scenarios.filter(x=>x.expected_status==='verified'),invalid=scenarios.filter(x=>x.expected_status==='abstained');
 function caseList(items){return items.map(x=><button key={x.case_id} disabled={busy} className={'case-button'+(x.case_id===caseId?' selected':'')} aria-current={x.case_id===caseId?'true':undefined} onClick={()=>changeCase(x.case_id)}>{caseText[x.case_id]||x.label}</button>)}
 if(workspace==='registry'&&registry!==null)return <RegistryWorkspace definitions={registry} replay={replay} onBack={()=>{setWorkspace('replay');requestAnimationFrame(()=>workspaceSwitchRef.current?.focus());}}/>;
 return <div className={'app'+(registry!==null?' registry-enabled':'')}>
   <SkipLink/>
   <header className={'top'+(!local&&registry===null?' public-nav':'')}><Brand/>{!local&&registry===null&&<ProductNavigation/>}<span className="execution">{live?'Local run':'Recorded demo'}</span>{registry!==null&&<button className="workspace-switch" ref={workspaceSwitchRef} disabled={busy} onClick={()=>setWorkspace('registry')}>Saved investigations <Icon name="external"/></button>}<a className="github" href="https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline" target="_blank" rel="noreferrer">GitHub <Icon name="external"/></a></header>
   <div className="workspace">
   <aside className="sidebar"><h2>Investigations</h2><nav aria-label="Investigation scenarios"><div className="nav-section">{caseList(valid)}</div><h3>Data quality</h3><div className="nav-section">{caseList(invalid)}</div></nav><div className="sidebar-footer">Synthetic clickstream · v2</div></aside>
   <main className="main" id="main-content" tabIndex={-1}>
     <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">{reportAnnouncement(report,(caseText[caseId]||caseId)+', '+modeText[mode])}</p>
     <label className="mobile-case"><span className="sr-only">Case</span><select aria-label="Case" value={caseId} onChange={e=>changeCase(e.target.value)} disabled={busy||!replay}>{scenarios.map(x=><option key={x.case_id} value={x.case_id}>{caseText[x.case_id]||x.label}</option>)}</select></label>
     <header className="page-heading"><h1>Conversion investigation</h1><p>Check changes in the share of sessions with a purchase against source counts. No new BI platform required.</p><div className="onboarding-links"><a href={samplePackUrl} download="conversion-decline.evidence-pack.json">Download sample pack (decline)</a><a href="https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline#quickstart-no-model-or-spark" target="_blank" rel="noreferrer">Run locally <Icon name="external"/></a><span>Baseline needs no model. Analyst modes are experimental.</span></div></header>
     <div className="toolbar">
      <div className="mode-control"><span>Mode</span><div className="segmented" role="group" aria-label="Investigation mode">{Object.entries(modeText).map(([k,v])=><button key={k} aria-pressed={mode===k} disabled={busy||!replay} onClick={()=>changeMode(k)}>{v}</button>)}</div></div>
      {report?.periods&&<div className="periods"><div><span>Before</span><span className="date-box"><Icon name="calendar"/>{dateRange(report.periods.before,true)}</span></div><div><span>After</span><span className="date-box"><Icon name="calendar"/>{dateRange(report.periods.after,true)}</span></div></div>}
      {local&&<div className="local-actions"><button className="control primary" disabled={busy||!report} onClick={runLive}>{busy?'Running…':'Run locally'}</button>{live&&<button className="text-button" onClick={()=>setLive(null)}>Recorded replay</button>}</div>}
     </div>
     <div className="tab-rail"><div className="tabs" role="tablist" aria-label="Investigation report">{tabs.map(t=><button key={t} id={'tab-'+t} role="tab" ref={el=>tabRefs.current[t]=el} aria-selected={tab===t} aria-controls={'panel-'+t} tabIndex={tab===t?0:-1} onClick={()=>selectTab(t)} onKeyDown={e=>tabKey(e,t)}>{t}</button>)}</div>{quality&&<div className="quality-indicator"><span>Data quality</span><span className={'status '+(quality.valid?'valid':'withheld')}><Icon name={quality.valid?'check':'warning'}/>{quality.valid?'Valid':'Invalid'}</span></div>}</div>
     {tabs.filter(t=>t!==tab||!report).map(t=><div hidden role="tabpanel" key={t} id={'panel-'+t} aria-labelledby={'tab-'+t}/>)}
     {error&&<div role="alert" className="error">{error}</div>}
     {busy&&<div role="status" className="run-status">Local investigation running; showing the previous result until it completes.</div>}
     {report?<div className="tab-content" role="tabpanel" aria-labelledby={'tab-'+tab} id={'panel-'+tab} tabIndex={0}>{tab==='Overview'?<Overview report={report} showEvidence={()=>selectTab('Evidence',true)}/>:tab==='Evidence'?<Evidence report={report}/>:<Benchmark replay={replay}/>}</div>:!error&&<p className="loading" role="status">Loading recorded evidence…</p>}
     {report&&<footer className="run-footer">{tab==='Benchmark'?<><span>Recorded synthetic benchmark · frozen v2 suite</span><span>{replay.model_id}</span></>:<><span>{report.execution==='local_live'?'Local synthetic execution':'Recorded synthetic evaluation'} · {report.telemetry.model_calls?'Local Ollama':'Deterministic tools'} · {report.telemetry.model_calls} model calls</span><span>{report.status==='verified'?'Verified report':'Report withheld'} · Frozen fixture {report.case_id}</span></>}</footer>}
   </main></div>
 </div>;
}
createRoot(document.getElementById('root')).render(<App/>);
