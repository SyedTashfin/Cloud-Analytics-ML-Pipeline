// The receipt commits to the exact report bytes, not a canonicalized document.
// This client check proves only byte equality against the displayed digest.
export async function checkReportBytes(reportText,expectedDigest,subtle=globalThis.crypto?.subtle){
  if(!subtle||!(/^[a-f0-9]{64}$/).test(expectedDigest))throw new Error('Report check unavailable');
  const digest=await subtle.digest('SHA-256',new TextEncoder().encode(reportText));
  const actual=Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('');
  return actual===expectedDigest;
}
