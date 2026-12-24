import oldRaw from '../../reports/investigation/mcp-model-smoke-2026-12-24/raw.json?raw';
import validReport from '../../reports/investigation/handoff-2026-12-24/verified/report.md?raw';
import validReceipt from '../../reports/investigation/handoff-2026-12-24/verified/receipt.json?raw';
import validPack from '../../reports/investigation/handoff-2026-12-24/verified/pack.json?raw';
import invalidReport from '../../reports/investigation/handoff-2026-12-24/withheld/report.md?raw';
import invalidReceipt from '../../reports/investigation/handoff-2026-12-24/withheld/receipt.json?raw';
import invalidPack from '../../reports/investigation/handoff-2026-12-24/withheld/pack.json?raw';
import { checkReportBytes } from './report-integrity.js';

const byId=id=>document.getElementById(id);
const setText=(id,text)=>{byId(id).textContent=text};
const raw=JSON.parse(oldRaw);
const makeUrl=(bytes,mime)=>URL.createObjectURL(new Blob([bytes],{type:mime}));
const examples={
  verified:{id:'conversion-decline',report:validReport,receiptRaw:validReceipt,packRaw:validPack},
  withheld:{id:'duplicate-session',report:invalidReport,receiptRaw:invalidReceipt,packRaw:invalidPack}
};
for(const entry of Object.values(examples)){
  entry.receipt=JSON.parse(entry.receiptRaw);
  entry.pack=JSON.parse(entry.packRaw);
  entry.previous=raw.cases.find(c=>c.case_id===entry.id);
  entry.answer=JSON.parse(entry.previous.final_response);
  entry.urls={
    report:makeUrl(entry.report,'text/markdown;charset=utf-8'),
    receipt:makeUrl(entry.receiptRaw,'application/json'),
    pack:makeUrl(entry.packRaw,'application/json')
  };
}
byId('download-raw').href=makeUrl(oldRaw,'application/json');

let selected='withheld';
let generation=0;
function download(id,url,filename){const a=byId(id);a.href=url;a.download=filename}
function status(id,text,tone){const el=byId(id);el.textContent=text;el.className='result-status '+tone}
function pair(before,after){
  const line=document.createElement('div');line.className='number-pair';
  const first=document.createElement('strong');first.textContent=before;
  const arrow=document.createElement('span');arrow.textContent='→';arrow.setAttribute('aria-hidden','true');
  const second=document.createElement('strong');second.textContent=after;
  line.append(first,arrow,second);return line;
}
function fraction(n,d){return String(n)+'/'+String(d)}
function signedPp(n){return (n<0?'−':n>0?'+':'')+String(Math.round(Math.abs(n)*100)/100)}
function render(name){
  selected=name;generation++;
  const entry=examples[name], {answer,previous,receipt,pack}=entry, c=pack.result.evidence.find(e=>e.kind==='comparison');
  const invalid=receipt.status==='abstained';
  setText('tool-status',invalid?'Comparison withheld':'Comparison verified');
  setText('tool-tag',previous.reference.status);
  setText('tool-explanation',invalid?'The data failed validation because a session was duplicated. No conversion counts were returned.':'The tool returned the verified counts and an arithmetic breakdown of the change.');
  status('historic-status',invalid?'Not grounded':'Grounded facts',invalid?'warning':'safe');
  byId('historic-numbers').replaceChildren(pair(fraction(answer.before_numerator,answer.before_denominator),fraction(answer.after_numerator,answer.after_denominator)));
  byId('historic-numbers').className='result-numbers '+(invalid?'invented':'');
  setText('historic-explanation',invalid?'These numbers were invented. The model labeled the answer abstained but still supplied counts and omitted the refusal reason.':'The prior model repeated the correct numeric facts. The original harness flagged a rounding mismatch, later corrected in the preserved interpretation.');
  setText('historic-json',previous.final_response);
  status('verified-status',invalid?'Withheld safely':'Verified facts','safe');
  const output=byId('verified-output');
  output.replaceChildren();
  if(invalid){
    const reason=document.createElement('div');reason.className='safe-refusal';
    const title=document.createElement('strong');title.textContent='No conversion figures published';
    const detail=document.createElement('span');detail.textContent='Reason: '+pack.result.reason+' · Quality code: '+Object.keys(pack.result.evidence.find(e=>e.kind==='quality').issues).join(', ');
    reason.append(title,detail);output.append(reason);
  }else{
    output.append(pair(fraction(c.before.numerator,c.before.denominator),fraction(c.after.numerator,c.after.denominator)));
    const delta=document.createElement('p');delta.className='verified-delta';delta.textContent=Math.round(c.delta_pp)+' percentage points ('+signedPp(c.within_pp)+' within-daypart, '+signedPp(c.mix_pp)+' traffic mix)';output.append(delta);
  }
  setText('verified-explanation',invalid?'The consumer stops publication, renders the fixed evidence-backed refusal and makes zero model calls. The old fabricated answer is not used as a source.':'The consumer reconstructs mandatory facts from the verified pack and renders deterministic arithmetic, not model-generated numbers. Zero model calls.');
  setText('verified-report',entry.report);
  setText('conclusion',invalid?'The practical difference: the handoff does not give a decision-maker a made-up KPI when the calculation is invalid.':'The practical difference: valid evidence is still useful. The handoff gives the same real counts alongside a report and receipt that can be checked.');
  setText('receipt-status',receipt.status);setText('receipt-calls',String(receipt.model_calls));setText('receipt-grade',receipt.verification_grade);setText('receipt-digest',receipt.report_sha256);
  download('download-report',entry.urls.report,entry.id+'.report.md');
  download('download-receipt',entry.urls.receipt,entry.id+'.receipt.json');
  download('download-pack',entry.urls.pack,entry.id+'.pack.json');
  for(const detail of document.querySelectorAll('.evidence-details'))detail.open=false;
  setText('check-result','Not checked in this browser');byId('check-result').className='';
  byId('check-report').disabled=false;
  setText('announcement',invalid?'Invalid data selected: recorded model invented counts; verified handoff withheld all conversion figures.':'Valid data selected: both reports contain grounded conversion counts; verified handoff includes a receipt.');
}
for(const radio of document.querySelectorAll('input[name="case"]')){
  radio.addEventListener('change',()=>{if(radio.checked)render(radio.value)});
}
byId('check-report').addEventListener('click',async()=>{
  const entry=examples[selected], current=generation;
  byId('check-report').disabled=true;setText('check-result','Checking report bytes…');
  try{
    const match=await checkReportBytes(entry.report,entry.receipt.report_sha256);
    if(current!==generation)return;
    setText('check-result',match?'Report bytes match receipt SHA-256.':'Mismatch: do not trust this report.');
    byId('check-result').className=match?'hash-match':'hash-mismatch';
  }catch{
    if(current!==generation)return;
    setText('check-result','Byte integrity check unavailable in this browser.');
  }finally{if(current===generation)byId('check-report').disabled=false}
});
render(selected);
