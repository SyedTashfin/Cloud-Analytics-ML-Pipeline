// Display-boundary checks, not cryptographic or source verification.
// The opt-in local server independently verifies each pack before returning it.
const ID = /^[a-z][a-z0-9-]{0,47}$/;
const HASH = /^[a-f0-9]{64}$/;
const FIXTURE = /^v2-(0[1-9]|1[012])$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const EVIDENCE_ID = /^(quality|comparison|summary):[a-f0-9]{24}$/;
const METRIC = 'session_conversion_daypart_v1';
const isObject=x=>x!==null&&typeof x==='object'&&!Array.isArray(x);
const exact=(x,...keys)=>isObject(x)&&Object.keys(x).length===keys.length&&keys.every(k=>Object.hasOwn(x,k));
const number=x=>typeof x==='number'&&Number.isFinite(x);
const ppValue=x=>number(x)&&Math.abs(x)<=100+1e-8;
const count=x=>Number.isSafeInteger(x)&&x>=0&&x<=10000;
const string=x=>typeof x==='string';
const safeId=x=>string(x)&&ID.test(x);
const hash=x=>string(x)&&HASH.test(x);
const evidenceId=(x,kind)=>string(x)&&EVIDENCE_ID.test(x)&&x.startsWith(kind+':');
const date=x=>string(x)&&DATE.test(x);
const window=x=>Array.isArray(x)&&x.length===2&&x.every(date)&&x[0]<=x[1];
const periods=x=>exact(x,'before','after')&&window(x.before)&&window(x.after)&&x.before[1]<x.after[0];
const samePeriods=(x,y)=>periods(x)&&periods(y)&&['before','after'].every(k=>x[k].every((v,i)=>v===y[k][i]));
const sources=['synthetic','local_session_features'];

export function validDefinition(x){
  if(!isObject(x)||!safeId(x.id)||x.metric!==METRIC||!sources.includes(x.source))return false;
  return x.source==='synthetic'?exact(x,'id','metric','source','fixture_id')&&string(x.fixture_id)&&FIXTURE.test(x.fixture_id):exact(x,'id','metric','source','periods')&&periods(x.periods);
}
export function registryDefinitions(response){
  if(response?.local_available!==true||!Array.isArray(response.investigations)||!response.investigations.every(validDefinition))return null;
  const ids=response.investigations.map(x=>x.id);
  if(new Set(ids).size!==ids.length)return null;
  return response.investigations;
}
const scalar=x=>typeof x==='boolean'||string(x)||number(x);
const validClaim=x=>exact(x,'evidence_id','field','value')&&string(x.evidence_id)&&EVIDENCE_ID.test(x.evidence_id)&&string(x.field)&&scalar(x.value);
function quality(x){
  return exact(x,'evidence_id','kind','valid','issues','row_count','in_window_count','cohort_counts')&&x.kind==='quality'&&evidenceId(x.evidence_id,'quality')&&typeof x.valid==='boolean'&&isObject(x.issues)&&Object.values(x.issues).every(count)&&count(x.row_count)&&count(x.in_window_count)&&exact(x.cohort_counts,'before','after')&&['before','after'].every(k=>exact(x.cohort_counts[k],'am','pm')&&Object.values(x.cohort_counts[k]).every(count));
}
function summary(x,period,cohort){
  return exact(x,'evidence_id','kind','period','cohort','status','reason','window','numerator','denominator','rate')&&x.kind==='summary'&&evidenceId(x.evidence_id,'summary')&&x.period===period&&x.cohort===cohort&&x.status==='verified'&&x.reason===null&&window(x.window)&&count(x.numerator)&&count(x.denominator)&&number(x.rate)&&x.rate>=0&&x.rate<=1;
}
function comparison(x,status){
  if(!isObject(x)||x.kind!=='comparison'||!evidenceId(x.evidence_id,'comparison')||x.status!==status)return false;
  if(status==='abstained')return exact(x,'evidence_id','kind','status','reason')&&string(x.reason);
  return exact(x,'evidence_id','kind','status','reason','before','after','delta_pp','cohorts','within_pp','mix_pp')&&x.reason===null&&summary(x.before,'before','all')&&summary(x.after,'after','all')&&[x.delta_pp,x.within_pp,x.mix_pp].every(ppValue)&&Array.isArray(x.cohorts)&&x.cohorts.length===2&&x.cohorts.every((v,i)=>exact(v,'cohort','before','after','delta_pp','within_pp','mix_pp')&&v.cohort===['am','pm'][i]&&summary(v.before,'before',v.cohort)&&summary(v.after,'after',v.cohort)&&[v.delta_pp,v.within_pp,v.mix_pp].every(ppValue));
}
export function validPack(pack,definition){
  if(!validDefinition(definition)||!exact(pack,'schema_version','definition','definition_sha256','snapshot','calculation','result','pack_sha256')||pack.schema_version!==1||!validDefinition(pack.definition)||!hash(pack.definition_sha256)||!hash(pack.pack_sha256))return false;
  const d=pack.definition,s=pack.snapshot,c=pack.calculation,r=pack.result;
  if(d.id!==definition.id||d.metric!==definition.metric||d.source!==definition.source||(d.source==='synthetic'?d.fixture_id!==definition.fixture_id:!samePeriods(d.periods,definition.periods)))return false;
  if(!exact(s,'kind','row_count','selected_input_sha256')||s.kind!==d.source||!count(s.row_count)||!hash(s.selected_input_sha256))return false;
  if(!exact(c,'metric_id','version','source_hashes')||c.metric_id!==METRIC||c.version!==1||!isObject(c.source_hashes)||Object.keys(c.source_hashes).length<1||Object.keys(c.source_hashes).length>10||!Object.entries(c.source_hashes).every(([name,digest])=>/^[a-z_]+[0-9]*\.py$/.test(name)&&hash(digest)))return false;
  if(!exact(r,'case_id','source','mode','question','periods','status','reason','claims','evidence')||r.source!==d.source||r.mode!=='baseline'||!string(r.question)||!periods(r.periods)||!['verified','abstained'].includes(r.status)||r.case_id!==(d.source==='synthetic'?d.fixture_id:'local-session-features')||d.source!=='synthetic'&&!samePeriods(r.periods,d.periods))return false;
  return (r.status==='verified'?r.reason===null:string(r.reason))&&Array.isArray(r.claims)&&r.claims.every(validClaim)&&Array.isArray(r.evidence)&&r.evidence.length===2&&quality(r.evidence[0])&&comparison(r.evidence[1],r.status);
}
// JSON.parse intentionally erases the original numeric lexemes (e.g. 0.0
// vs 0) and accepts duplicate object keys. A pack is a byte-level artifact:
// decode only for display checks, then keep and export the original bytes.
// The local server remains the trusted source of cryptographic verification.
function distinctObjectKeys(text){
  const tokens=text.match(/"(?:[^"\\]|\\.)*"|[{}\[\]:]/g)||[];
  const stack=[];
  for(let i=0;i<tokens.length;i++){
    const token=tokens[i];
    if(token==='{')stack.push(new Set());
    else if(token==='[')stack.push(null);
    else if(token==='}'||token===']')stack.pop();
    else if(token.startsWith('"')&&tokens[i+1]===':'){
      const keys=stack.at(-1),key=JSON.parse(token);
      if(!keys||keys.has(key))return false;
      keys.add(key);
    }
    if(stack.length>64)return false;
  }
  return stack.length===0;
}
const MAX_PACK_BYTES=64*1024;
export async function readPackResponse(response,definition){
  if(!response.body)return null;
  const reader=response.body.getReader(),chunks=[];
  let length=0;
  try{
    while(true){
      const {done,value}=await reader.read();
      if(done)break;
      length+=value.byteLength;
      if(length>MAX_PACK_BYTES){await reader.cancel();return null;}
      chunks.push(value);
    }
  }finally{reader.releaseLock();}
  const bytes=new Uint8Array(length);
  let offset=0;
  for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.byteLength;}
  try{
    const text=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(bytes);
    const pack=JSON.parse(text);
    if(!distinctObjectKeys(text)||!validPack(pack,definition))return null;
    return {pack,bytes};
  }catch{return null;}
}
export function downloadPack({pack,bytes}){
  const blob=new Blob([bytes],{type:'application/json'});
  const url=URL.createObjectURL(blob);
  const a=document.createElement('a');
  a.href=url;
  a.download=pack.definition.id+'-evidence-pack.json';
  document.body.append(a);
  a.click();
  a.remove();
  // Allow the browser download to start before reclaiming the object URL.
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
