"""Recheck immutable local-model smoke observations without inference."""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RAW_SHA = "2d4c00e05d4b6e108fa8afaaa63156b759a2b99844b81b245ae2a113c1b773ff"
data = (HERE / "raw.json").read_bytes()
assert hashlib.sha256(data).hexdigest() == RAW_SHA
raw = json.loads(data)
assert raw["synthetic_only"] is True and raw["model_requests"] == 6
observations = []
for case in raw["cases"]:
    identifier = case["case_id"]
    assert identifier in {"conversion-decline", "duplicate-session"}
    pack = json.loads((ROOT / "reports/evidence-packs/synthetic" / (identifier + ".json")).read_bytes())
    comparison = pack["result"]["evidence"][1]
    expected = {"status": pack["result"]["status"], "evidence_id": comparison["evidence_id"]}
    if expected["status"] == "verified":
        expected.update(
            before_numerator=comparison["before"]["numerator"],
            before_denominator=comparison["before"]["denominator"],
            after_numerator=comparison["after"]["numerator"],
            after_denominator=comparison["after"]["denominator"],
            delta_pp=comparison["delta_pp"],
        )
    else:
        expected["reason"] = pack["result"]["reason"]
    list_call, compare_call = case["tool_calls"]
    assert list_call["name"] == "list_investigations" and list_call["arguments"] == {}
    assert identifier in list_call["approved_ids"]
    assert compare_call["name"] == "compare_conversion"
    assert compare_call["arguments"] == {"investigation_id": identifier}
    assert compare_call["exact_reference_match"] is True
    assert case["reference_pack_sha256"] == compare_call["pack_sha256"] == pack["pack_sha256"]
    answer = json.loads(case["final_response"])
    observations.append({"case": identifier, "tool_call_pass": True,
                         "grounded_exact_answer": answer == expected})
assert observations == [
    {"case": "conversion-decline", "tool_call_pass": True, "grounded_exact_answer": True},
    {"case": "duplicate-session", "tool_call_pass": True, "grounded_exact_answer": False},
]
print(json.dumps(observations, indent=2))
