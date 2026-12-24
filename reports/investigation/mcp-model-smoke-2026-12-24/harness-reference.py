"""Portable reference of the original two-case smoke (path and preflight adapted).
Run against the source commit cited in README; the original strict comparison
is deliberately preserved, including its rounding discrepancy.
"""
import asyncio,json,hashlib,time,sys,urllib.request,urllib.error,os
from pathlib import Path
from importlib.metadata import version
import subprocess
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT=Path(os.environ["METRIC_EVIDENCE_ROOT"]).resolve(strict=True)
PINNED_COMMIT="cdf0c439f18f1b027972f2943244caac279ffa6e"
if subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip()!=PINNED_COMMIT or version("mcp")!="1.30.0":
    raise SystemExit("Require the pinned source checkout and MCP SDK 1.30.0")
MODEL="qwen2.5:3b-instruct"
URL="http://127.0.0.1:11434/v1/chat/completions"
MAX_TURNS=3

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
def complete(messages,tools):
    payload={"model":MODEL,"messages":messages,"tools":tools,"stream":False,"temperature":0,"max_tokens":300}
    req=urllib.request.Request(URL,data=json.dumps(payload).encode(),
                              headers={"Content-Type":"application/json"})
    with opener.open(req,timeout=35) as response:
        raw=response.read(1_000_001)
        if len(raw)>1_000_000: raise ValueError("response_limit")
        return json.loads(raw)["choices"][0]["message"]

def final_expected(pack):
    comparison=pack["result"]["evidence"][1]
    result={"status":pack["result"]["status"],"evidence_id":comparison["evidence_id"]}
    if result["status"]=="verified":
        result.update(
            before_numerator=comparison["before"]["numerator"],
            before_denominator=comparison["before"]["denominator"],
            after_numerator=comparison["after"]["numerator"],
            after_denominator=comparison["after"]["denominator"],
            delta_pp=round(comparison["delta_pp"],8))
    else: result["reason"]=pack["result"]["reason"]
    return result

async def run_case(session, tools, case_id):
    expected=json.loads((ROOT/"reports/evidence-packs/synthetic"/(case_id+".json")).read_text())
    target=final_expected(expected)
    system=("Use tools only for facts. First call list_investigations with {}. Then call "
            "compare_conversion with the requested investigation_id. After receiving the result, "
            "return a JSON object with exactly these keys for verified: status, before_numerator, "
            "before_denominator, after_numerator, after_denominator, delta_pp, evidence_id. "
            "For abstained use exactly status, reason, evidence_id; no conversion numbers. "
            "Use the comparison evidence_id, not quality or summary ID. No markdown.")
    messages=[{"role":"system","content":system},{"role":"user","content":f"Investigate {case_id}."}]
    record={"case_id":case_id,"model_requests":0,"tool_calls":[],"reference":target,
            "reference_pack_sha256":expected["pack_sha256"],"status":"not_grounded"}
    listed=False; matched=False
    for _ in range(MAX_TURNS):
        record["model_requests"]+=1
        try: answer=await asyncio.to_thread(complete,messages,tools)
        except urllib.error.HTTPError as error:
            record["failure"]="local_model_http_"+str(error.code)
            return record
        except Exception:
            record["failure"]="local_model_call_failed"
            return record
        calls=answer.get("tool_calls") or []
        if not calls:
            final=answer.get("content") or ""
            record["final_response"]=final[:1500]
            try:
                parsed=json.loads(final)
                valid=type(parsed) is dict and parsed==target
            except Exception:
                valid=False
            record["status"]="passed" if valid and matched and listed else "not_grounded"
            if record["status"]!="passed": record["failure"]="final_answer_or_tool_sequence_invalid"
            return record
        messages.append({"role":"assistant","content":answer.get("content") or "","tool_calls":calls})
        for call in calls:
            try:
                name=call["function"]["name"]
                raw_args=call["function"]["arguments"]
                arguments=json.loads(raw_args) if isinstance(raw_args,str) else raw_args
                if name=="list_investigations" and arguments=={} and not listed and not matched:
                    result=await session.call_tool(name,arguments)
                    if result.isError: raise ValueError
                    content=result.structuredContent
                    approved={entry["id"] for entry in content["investigations"]}
                    if case_id not in approved: raise ValueError
                    listed=True
                    record["tool_calls"].append({"name":name,"arguments":arguments,
                                                 "approved_ids":sorted(approved)})
                elif name=="compare_conversion" and arguments=={"investigation_id":case_id} and listed and not matched:
                    result=await session.call_tool(name,arguments)
                    if result.isError: raise ValueError
                    content=result.structuredContent
                    if content!=expected: raise ValueError
                    matched=True
                    record["tool_calls"].append({"name":name,"arguments":arguments,
                                                 "exact_reference_match":True,
                                                 "pack_sha256":content["pack_sha256"],
                                                 "facts":final_expected(content)})
                else:
                    record["failure"]="unexpected_tool_or_argument"
                    record["tool_calls"].append({"name":str(name)[:80],"accepted":False})
                    return record
                messages.append({"role":"tool","tool_call_id":call.get("id",""),"name":name,
                                 "content":json.dumps(content,separators=(",",":"))})
            except Exception:
                record["failure"]="tool_response_refused"
                return record
    record["failure"]="model_turn_budget_exhausted"
    return record

async def main():
    params=StdioServerParameters(command=sys.executable,args=[
        str(ROOT/"scripts/serve_investigation_mcp.py"),"--registry",
        str(ROOT/"examples/registry.frozen.json")])
    start=time.monotonic()
    async with stdio_client(params) as (read,write):
        async with ClientSession(read,write) as session:
            await session.initialize()
            found=(await session.list_tools()).tools
            names=sorted(t.name for t in found)
            assert names==["compare_conversion","list_investigations"]
            tools=[{"type":"function","function":{"name":t.name,"description":t.description,
                     "parameters":t.inputSchema}} for t in found]
            first=await run_case(session,tools,"conversion-decline")
            cases=[first]
            if not first.get("failure","").startswith("local_model_"):
                cases.append(await run_case(session,tools,"duplicate-session"))
    receipt={"status":"passed" if len(cases)==2 and all(c["status"]=="passed" for c in cases) else "not_grounded",
             "model":MODEL,"model_endpoint":"local_ollama_chat_completions",
             "mcp_sdk":"1.30.0","repository_commit":"cdf0c439f18f1b027972f2943244caac279ffa6e",
             "cases":cases,"model_requests":sum(c["model_requests"] for c in cases),
             "elapsed_seconds":round(time.monotonic()-start,3),"synthetic_only":True}
    print(json.dumps(receipt,sort_keys=True))
    return receipt
asyncio.run(asyncio.wait_for(main(),timeout=260))
