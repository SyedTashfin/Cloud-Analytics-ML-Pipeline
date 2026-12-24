import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

const modeText = { baseline: 'Deterministic baseline', single: 'Single analyst', multi: 'Specialist pair' };
const caseText = {'v2-01':'Stable conversion, more sessions','v2-02':'Cohorts worsen, overall rate rises','v2-03':'Offsetting conversion and mix','v2-04':'Conversion improvement','v2-05':'Conversion decline','v2-06':'Zero conversion, valid data','v2-07':'Traffic-mix decline','v2-08':'Minimum sample, opposing cohorts','v2-09':'Missing after-period sessions','v2-10':'Duplicate session','v2-11':'Purchase count disagreement','v2-12':'Session outside date windows'};
const roleText = { analyst: 'Analyst', verification: 'Quality reviewer', single: 'Analyst' };
const reasonText = {
  invalid_data: 'The dataset failed its quality checks.',
  insufficient_sessions: 'One or more periods or cohorts have too few sessions to verify a comparison.',
  duplicate_session: 'Duplicate session identifiers',
  purchase_label_mismatch: 'Purchase labels disagree with purchase counts',
  outside_periods: 'Session dates outside the declared windows',
  missing_rows: 'Missing session rows',
};
const pretty = (value) => String(value ?? 'Not reported').replaceAll('_', ' ');
const reason = (value) => reasonText[value] || pretty(value);
const fmt = (n, decimals = 1) => Number.isFinite(n) ? new Intl.NumberFormat('en-GB', {maximumFractionDigits:decimals}).format(Math.abs(n) < 1e-8 ? 0 : n) : '—';
const pct = n => Number.isFinite(n) ? fmt(n * 100) + '%' : '—';
const pp = (n, unit = true, decimals = 1) => !Number.isFinite(n) ? '—' : (n < -1e-8 ? '−' : n > 1e-8 ? '+' : '') + fmt(Math.abs(n), decimals) + (unit ? ' pp' : '');
const tone = n => n < -1e-8 ? 'negative' : n > 1e-8 ? 'positive' : '';
const month = (d) => new Date(d + 'T00:00:00Z').toLocaleDateString('en-GB', {month:'short',timeZone:'UTC'});
function dateRange(pair) {
  if (!pair?.length) return '—';
  const [a,b]=pair;
  if (a.slice(0,7) === b.slice(0,7)) return Number(a.slice(8)) + '–' + Number(b.slice(8)) + ' ' + month(b);
  return Number(a.slice(8)) + ' ' + month(a) + '–' + Number(b.slice(8)) + ' ' + month(b);
}
function fullPeriods(p) {
  if (!p) return '';
  const y1=p.before[0].slice(0,4), y2=p.after[1].slice(0,4);
  return dateRange(p.before) + (y1!==y2?' '+y1:'')+' vs '+dateRange(p.after)+' '+y2;
}
function summaryText(c) {
  const values=c.cohorts.map(x=>x.delta_pp);
  const overall = c.delta_pp < -1e-8 ? 'Conversion fell.' : c.delta_pp > 1e-8 ? 'Conversion rose.' : 'Overall conversion was unchanged.';
  const cohort = values.every(n=>n< -1e-8) ? 'Both cohort conversion rates fell' : values.every(n=>n>1e-8) ? 'Both cohort conversion rates rose' : values.every(n=>Math.abs(n)<1e-8) ? 'Cohort conversion rates were unchanged' : 'Cohort conversion rates changed unevenly';
  if(values.every(n=>n< -1e-8) && c.mix_pp< -1e-8) return 'Both cohort conversion rates fell and the traffic mix shifted. The decomposition is arithmetic, not proof of cause.';
  const mix = Math.abs(c.mix_pp)<1e-8 ? 'traffic mix had no measured contribution.' : 'traffic mix contributed '+pp(c.mix_pp)+'.';
  return overall+' '+cohort+'; '+mix+' The decomposition is arithmetic, not proof of cause.';
}
function ContributionChart({comparison:c}) {
  const max = Math.max(20, Math.ceil((Math.max(Math.abs(c.within_pp),Math.abs(c.mix_pp))+5)/5)*5);
  const ticks=Array.from({length:9},(_,i)=>-max+max*i/4);
  return <figure className="contribution" aria-label={'Conversion change decomposition: within cohort '+pp(c.within_pp)+', traffic mix '+pp(c.mix_pp)}>
    <div className="chart-content">
      <div className="chart-labels" aria-hidden="true"><div>Within-cohort</div><div>Traffic mix</div></div>
      <div className="plot" aria-hidden="true">
        {[c.within_pp,c.mix_pp].map((n,i)=><div className="plot-row" key={i}>
          <div className="bar" style={{left:(n < 0 ? 50-Math.abs(n)/max*50 : 50)+'%',width:Math.abs(n)/max*50+'%',background:n<0?'var(--bar-red)':'var(--bar-blue)'}}></div>
          <span className={'bar-value '+tone(n)+(n<0?' align-left':' align-right')} style={{left:(50+n/max*50)+'%'}}>{pp(n)}</span>
        </div>)}
        <div className="zero-line" />
        <div className="ticks">{ticks.map((n,i)=><span key={i}>{n<0?'−':''}{fmt(Math.abs(n))}</span>)}</div>
      </div>
    </div>
    <figcaption>Change in conversion (percentage points)</figcaption>
  </figure>;
}
function EvidenceInspector({report,replay,open,setOpen,inspectRef}) {
  const q = report.evidence.find(x=>x.kind==='quality');
  const verified=report.status==='verified';
  const traceLabel = w => {
    const trace=w.tool_trace?.map(x=>({compare_rates:'read comparison',read_quality:'read quality'}[x.tool]||pretty(x.tool))).filter(Boolean);
    return trace?.length ? [...new Set(trace)].join(', ') : w.status==='ok'?'No tool call recorded':pretty(w.status);
  };
  return <aside className="inspector" ref={inspectRef} tabIndex={-1} aria-label="Evidence and run trace">
    <h2>Evidence and run trace</h2>
    <dl className="evidence-summary">
      <div><dt>Data quality</dt><dd className={q.valid?'':'negative'}>{q.valid?'accepted':'rejected'}</dd></div>
      {report.workers.map(w=><div key={w.role}><dt>{roleText[w.role]||pretty(w.role)}</dt><dd>{traceLabel(w)}</dd></div>)}
      {!report.workers.length&&<div><dt>Model workers</dt><dd>none used</dd></div>}
      <div><dt>Required claims</dt><dd className={verified?'':'negative'}>{verified?'verified':'numeric claims withheld'}</dd></div>
    </dl>
    {open && <div className="evidence-details">
      <h3>Provenance</h3>
      {report.trace_redacted&&<p role="note">Some trace metadata was withheld because it failed validation.</p>}
      <p>{report.execution==='local_live'?'Local execution':'Recorded replay'} · Frozen synthetic v2 suite</p>
      <dl className="small-details">
        <div><dt>Case</dt><dd>{report.case_id}</dd></div>
        {verified&&<div><dt>Source rows</dt><dd>{q.row_count} total · {q.in_window_count} in window</dd></div>}
        <div><dt>Runtime</dt><dd>{fmt(report.telemetry.wall_seconds,3)} s</dd></div>
        <div><dt>Model calls</dt><dd>{report.telemetry.model_calls}</dd></div>
        <div><dt>Tokens</dt><dd>{report.telemetry.prompt_tokens ?? '—'} input / {report.telemetry.completion_tokens ?? '—'} output</dd></div>
        <div><dt>Claims</dt><dd>{pretty(report.published_claim_origin)}</dd></div>
      </dl>
      {Object.entries(q.issues||{}).length>0 && <div className="quality-issues"><h3>Quality findings</h3><ul>{Object.entries(q.issues).map(([k,v])=><li key={k}>{reason(k)} ({v})</li>)}</ul></div>}
      {report.workers.map(w=><details className="ledger" key={w.role}>
        <summary>{roleText[w.role]||pretty(w.role)} — {pretty(w.status)}</summary>
        <p>Reason: {pretty(w.reason_code)} · {w.model_calls} calls</p>
        <h4>Recorded tool trace</h4>
        <ul>{(w.tool_trace||[]).map((t,i)=><li key={i}>{pretty(t.tool)} {t.alias && <code>{t.alias}</code>}</li>)}</ul>
        <h4>Selected evidence IDs</h4>
        <ul className="ids">{(w.selected_evidence_ids||[]).map(id=><li key={id}><code>{id}</code></li>)}</ul>
        {!w.selected_evidence_ids?.length&&<p>No evidence selected.</p>}
      </details>)}
      <details className="ledger">
        <summary>Published evidence ledger ({report.claims.length})</summary>
        <p>Numeric values are projected from the evidence tool, not generated by a model.</p>
        <ul className="claim-list">{report.claims.map((c,i)=><li key={i}><strong>{c.field}</strong><span>{typeof c.value==='number'?fmt(c.value,8):String(c.value)}</span><code>{c.evidence_id}</code></li>)}</ul>
      </details>
      <details className="ledger"><summary>Benchmark results (12 frozen cases)</summary>
        <p>Recorded synthetic evaluation with {replay.model_id}. The published results agree with the deterministic reference in all three modes.</p>
        <table className="benchmark-table"><thead><tr><th>Mode</th><th>Correct outcomes</th><th>Model selection</th><th>Calls</th></tr></thead>
          <tbody>{['baseline','single','multi'].map(m=>{const x=replay.summary[m];return <tr key={m}><th scope="row">{modeText[m]}</th><td>{x.correct_outcomes}/{x.cases}</td><td>{x.model_selection?x.model_selection.correct_decision_and_selection_cases+'/'+x.cases:'—'}</td><td>{x.model_calls_total}</td></tr>})}</tbody>
        </table>
        <p>The specialist pair produced complete model selections more consistently than the single analyst, but made twice as many calls. Published numeric accuracy did not improve.</p>
        <a href="https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/tree/main/reports/investigation/v2" target="_blank" rel="noreferrer">Read the benchmark methodology and raw report</a>
      </details>
      <details className="ledger"><summary>Frozen report fingerprint</summary><code className="hash">{replay.report_sha256}</code></details>
    </div>}
    <div className="inspector-footer">
      <p>{report.execution==='local_live'?'Local synthetic execution':'Recorded synthetic evaluation'} · {report.telemetry.model_calls ? 'Local Ollama' : 'Deterministic tools'} · {report.telemetry.model_calls} model calls</p>
      <button className="text-button" onClick={()=>setOpen(!open)} aria-expanded={open}>{open?'Hide source evidence':'View source evidence'}</button>
    </div>
  </aside>;
}
function Report({report,replay,open,setOpen,inspectRef}) {
  const c=report.evidence.find(x=>x.kind==='comparison');
  const q=report.evidence.find(x=>x.kind==='quality');
  const b=c?.before,a=c?.after;
  const verified=report.status==='verified'&&c?.status==='verified';
  return <article className="report" aria-live="polite">
    <section className="analysis">
      <h1>Conversion investigation</h1>
      <p className="subtitle">Synthetic e-commerce session data{report.periods&&<> · {fullPeriods(report.periods)}</>}</p>
      {verified ? <>
        <div className="metrics" aria-label="Conversion rate comparison">
          <div className="metric"><strong>{pct(b.rate)}</strong><span>({b.numerator} / {b.denominator} sessions)</span></div>
          <div className="arrow" aria-hidden="true">→</div>
          <div className="metric"><strong>{pct(a.rate)}</strong><span>({a.numerator} / {a.denominator} sessions)</span></div>
          <div className={'metric delta '+tone(c.delta_pp)}><strong>{pp(c.delta_pp,false)}{Number.isFinite(c.delta_pp)&&Math.abs(c.delta_pp-Math.round(c.delta_pp))<1e-7?'.0':''}</strong><span>percentage points</span></div>
        </div>
        <h2>Decomposition of conversion change</h2>
        <ContributionChart comparison={c}/>
        <h2 className="daypart-title">By daypart</h2>
        <div className="table-scroll"><table className="cohort-table">
          <thead><tr><th scope="col">Daypart</th><th scope="col"><span>Conversion</span> <span className="date-heading">({dateRange(report.periods.before)})</span></th><th scope="col"><span>Conversion</span> <span className="date-heading">({dateRange(report.periods.after)})</span></th><th scope="col">Change</th></tr></thead>
          <tbody>{c.cohorts.map(row=><tr key={row.cohort}><th scope="row">{row.cohort.toUpperCase()}</th><td>{pct(row.before.rate)}</td><td>{pct(row.after.rate)}</td><td className={tone(row.delta_pp)}>{pp(row.delta_pp)}</td></tr>)}</tbody>
        </table></div>
        <p className="takeaway">{summaryText(c)}</p>
      </> : <div className="abstention">
        <h2>Comparison withheld</h2>
        <p className="abstain-reason">{reason(report.reason||c?.reason)}</p>
        <p>No verified conversion rate or change is published for this case. The investigation stops at the evidence gate rather than filling gaps with a model estimate.</p>
        {Object.keys(q?.issues||{}).length>0&&<><h3>Data quality findings</h3><ul>{Object.entries(q.issues).map(([k,v])=><li key={k}>{reason(k)} ({v})</li>)}</ul></>}
        {report.deterministic_gate_abstention&&<p className="gate-note">The deterministic gate blocked publication{report.execution==='recorded_replay'&&report.workers.length?' regardless of the recorded research worker selections':''}.</p>}
      </div>}
    </section>
    <EvidenceInspector {...{report,replay,open,setOpen,inspectRef}}/>
  </article>
}
function App() {
  const [replay,setReplay]=useState(null), [error,setError]=useState(''), [caseId,setCaseId]=useState('v2-05'), [mode,setMode]=useState('multi'), [local,setLocal]=useState(false), [live,setLive]=useState(null), [busy,setBusy]=useState(false), [open,setOpen]=useState(false);
  const inspector=useRef(null);
  useEffect(()=>{
    let cancelled=false;
    fetch(import.meta.env.BASE_URL+'replay.json',{cache:'no-cache'}).then(r=>{if(!r.ok)throw Error('Replay file unavailable');return r.json()}).then(data=>{if(!cancelled)setReplay(data)}).catch(()=>{if(!cancelled)setError('The recorded evidence could not be loaded. Please reload the page.')});
    if(['localhost','127.0.0.1','[::1]'].includes(location.hostname)) fetch('/api/scenarios',{cache:'no-store'}).then(r=>r.ok?r.json():null).then(d=>{if(!cancelled&&d?.local_available===true&&Array.isArray(d?.scenarios)&&Array.isArray(d?.modes))setLocal(true)}).catch(()=>{});
    return()=>{cancelled=true};
  },[]);
  const report=live??replay?.runs?.[mode]?.[caseId];
  const change=(setter,value)=>{setter(value);setLive(null);setError('');};
  async function runLive(){
    setBusy(true);setError('');
    try {
      const r=await fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({case_id:caseId,mode})});
      if(!r.ok)throw Error('Run failed');
      const data=await r.json();
      if(data.execution!=='local_live'||data.case_id!==caseId||data.mode!==mode||!['verified','abstained'].includes(data.status))throw Error('Unexpected report');
      setLive(data);
    } catch {setError('Local run did not complete. The recorded report is still available.');}
    finally {setBusy(false)}
  }
  function showEvidence(){setOpen(true);requestAnimationFrame(()=>{inspector.current?.focus({preventScroll:true});if(window.innerWidth<900)inspector.current?.scrollIntoView({block:'start',behavior:window.matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'})})}
  return <div className="shell">
    <header className="top"><div className="brand">Metric Evidence</div><nav aria-label="Project links"><span>{live?'Local run':'Recorded run'}</span><a href="https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline" target="_blank" rel="noreferrer">GitHub <span className="sr-only">(opens in a new tab)</span></a></nav></header>
    <div className="toolbar">
      <label className="field"><span>Case</span><select value={caseId} onChange={e=>change(setCaseId,e.target.value)} disabled={!replay||busy}>{replay?.scenarios.map(x=><option value={x.case_id} key={x.case_id}>{caseText[x.case_id]||x.label}</option>)||<option value="v2-05">Conversion decline</option>}</select></label>
      <label className="field mode"><span>Mode</span><select value={mode} onChange={e=>change(setMode,e.target.value)} disabled={!replay||busy}>{Object.entries(modeText).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></label>
      <div className="toolbar-actions">{local&&<><button className="secondary-button" disabled={busy||!report} onClick={runLive}>{busy?'Running…':'Run locally'}</button>{live&&<button className="text-button" onClick={()=>setLive(null)}>Recorded replay</button>}</>}<button className="primary-button" disabled={!report} onClick={showEvidence}>Open evidence</button></div>
    </div>
    {error&&<div role="alert" className="error">{error}</div>}
    {busy&&<div role="status" className="run-status">Local investigation running; showing the previous result until it completes.</div>}
    {report?<Report {...{report,replay,open,setOpen,inspectRef:inspector}}/>:!error&&<p className="loading" role="status">Loading recorded evidence…</p>}
  </div>;
}
createRoot(document.getElementById('root')).render(<App/>);
