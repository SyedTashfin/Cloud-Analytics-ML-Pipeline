#!/usr/bin/env python3
"""Offline release audit of pinned evidence, parity, fixtures and key decision metrics.

Does not rerun timed studies, Spark or models. SHA-256 pins historical bytes;
the runtime pack verifier independently checks aggregate arithmetic. The
checked-in manifest is a release pin, not a signature or proof of authorship.
"""
from __future__ import annotations

from collections import Counter
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from clickstream.investigation import fixtures_holdout, fixtures_v2  # noqa: E402
from clickstream.investigation.batch import verify_bundle  # noqa: E402
from clickstream.investigation.large_packs import verify_large_pack  # noqa: E402
from clickstream.investigation.metrics import deterministic_baseline  # noqa: E402
from clickstream.investigation.packs import verify_pack  # noqa: E402
from clickstream.investigation.registry import canonical_bytes, canonical_sha256  # noqa: E402

ACCEPTANCE = "reports/evidence-packs/acceptance-2026-12-24/run.json"
SCALE = "reports/evidence-packs/scale-2026-12-24/run.json"
BATCH = "reports/evidence-packs/batch-2026-12-24/"
LARGE = "reports/evidence-packs/large-profile-2026-12-24/"
RUNTIME = "reports/evidence-packs/runtime-compatibility-2026-12-24/run.json"
V2 = "reports/investigation/v2/live-qwen2.5-3b.json"
HOLDOUT = "reports/investigation/holdout-2026-12-24/"
HOLDOUT_MANIFEST = "docs/agent-holdout-manifest.json"
PINS = "reports/release-evidence-manifest.json"
FILES = frozenset([
    ACCEPTANCE, SCALE, BATCH + "first-measured-report.json", BATCH + "second-measured-report.json",
    LARGE + "aggregation-study.json", LARGE + "diversity-study.json",
    LARGE + "large-pack-v2.json", LARGE + "acceptance-receipt.json",
    LARGE + "large-pack-v2-current.json", LARGE + "acceptance-current.json", RUNTIME,
    V2, HOLDOUT + "scripted.json", HOLDOUT + "live-qwen2.5-3b.json", HOLDOUT + "freeze.json",
    HOLDOUT_MANIFEST, "src/clickstream/investigation/fixtures_v2.py",
    "src/clickstream/investigation/fixtures_holdout.py",
])
MAX_FILE_BYTES = 2 * 1024 * 1024


class AuditError(ValueError):
    """Fixed reason code, never emits artifact text."""


def require(condition, code):
    if not condition:
        raise AuditError(code)


def _unique(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, "invalid_json")
        out[key] = value
    return out


def _constant(_value):
    raise AuditError("invalid_json")


def _bytes(root, name):
    path = root / name
    require(path.is_file() and not path.is_symlink(), "artifact_missing")
    with path.open("rb") as file:
        raw = file.read(MAX_FILE_BYTES + 1)
    require(len(raw) <= MAX_FILE_BYTES, "artifact_size")
    return raw


def _json(raw):
    return json.loads(raw, object_pairs_hook=_unique, parse_constant=_constant)


def load_pinned(root):
    pins = _json(_bytes(root, PINS))
    require(set(pins) == {"schema_version", "sha256"} and pins["schema_version"] == 1
            and set(pins["sha256"]) == FILES, "pin_manifest_invalid")
    out = {}
    for name in sorted(FILES):
        raw = _bytes(root, name)
        require(hashlib.sha256(raw).hexdigest() == pins["sha256"][name], "artifact_hash_mismatch")
        if name.endswith(".json"):
            out[name] = _json(raw)
    return out


def audit_acceptance(data):
    require(data["status"] == "passed" and len(data["investigations"]) == 3, "acceptance_incomplete")
    count = 0
    for name, investigation in data["investigations"].items():
        observed = [investigation[transport]["pack"] for transport in ("cli", "http", "mcp")]
        require(observed[0] == observed[1] == observed[2] and investigation["identical"],
                "acceptance_parity")
        for pack in observed:
            require(verify_pack(pack)["valid"] and pack["definition"]["id"] == name, "pack_invalid")
            count += 1
    verification = data["verification"]
    changed = verification["changed_pack"]
    original = data["investigations"][changed["definition"]["id"]]["cli"]["pack"]
    require(verify_pack(changed)["valid"] and changed != original
            and verification["changed_source_rejected"]
            and verification["repeat_pack_sha256"] == original["pack_sha256"]
            and verification["offline_after_mutation"]["valid"], "acceptance_mutation")
    return count + 1


def audit_scale(data):
    require(data["status"] == "passed" and data["synthetic"] is True, "scale_incomplete")
    require([v["sessions"] for v in data["volumes"]] == [400, 2000, 10000], "scale_incomplete")
    for volume in data["volumes"]:
        pack = volume["pack"]
        require(verify_pack(pack)["valid"], "scale_pack_invalid")
        require(pack["snapshot"]["row_count"] == volume["sessions"], "scale_row_parity")
    require([v["source_verified"] for v in data["volumes"]] == [False, False, True], "scale_source_coverage")
    cap = data["over_cap"]
    require(cap["sessions"] == 10001 and cap["published"] is False, "scale_over_cap")
    return len(data["volumes"])


def audit_batches(reports):
    by_size = {}
    count = 0
    for report in reports:
        require(report["status"] == "passed"
                and sorted(row["registry_size"] for row in report["comparisons"]) == [3, 16],
                "batch_incomplete")
        for row in report["comparisons"]:
            size = row["registry_size"]
            bundle = row["batch"]["bundle"]
            seq = row["sequential"]["packs"]
            definitions = row["registry"]["investigations"]
            registry = {entry["id"]: entry for entry in definitions}
            require(len(seq) == len(registry) == size and bundle["packs"] == seq
                    and row["canonical_pack_parity"] is True
                    and verify_bundle(bundle, registry=registry)["valid"], "batch_parity")
            require(row["registry_sha256"] == canonical_sha256(row["registry"]), "batch_registry_hash")
            calls = row["sequential"]["pack_calls"]
            require(len(calls) == size and
                    [(c["id"], c["pack_sha256"]) for c in calls] ==
                    [(p["definition"]["id"], p["pack_sha256"]) for p in seq], "batch_call_parity")
            require(dict(Counter(p["result"]["status"] for p in seq)) == row["statuses"],
                    "batch_status_counts")
            ratio = row["sequential"]["wall_seconds"] / row["batch"]["wall_seconds"]
            require(math.isclose(ratio, row["elapsed_ratio_sequential_over_batch"], rel_tol=1e-12),
                    "batch_ratio")
            for pack in seq:
                require(verify_pack(pack)["valid"], "pack_invalid")
                count += 2  # one sequential pack and one exact batch entry
            if size in by_size:
                require(by_size[size] == bundle, "batch_repeat_parity")
            else:
                by_size[size] = bundle
    return count


def _exact(items, required):
    return isinstance(items, list) and len(items) == len(required) and set(items) == set(required)


def _selection(result, reference, mode):
    q = next(c for c in reference["claims"] if c["field"] == "valid")
    comp = next(c for c in reference["claims"] if c["field"] == "status")
    specifications = {
        "single": (["E01", "E08"], [q["evidence_id"], comp["evidence_id"]],
                   q["value"] and comp["value"] == "verified"),
        "analyst": (["E08"], [comp["evidence_id"]], comp["value"] == "verified"),
        "verification": (["E01"], [q["evidence_id"]], q["value"]),
    }
    roles = {"single"} if mode == "single" else {"analyst", "verification"}
    workers = result["workers"]
    require(len(workers) == len(roles) and {w["role"] for w in workers} == roles, "worker_coverage")
    choices = []
    for worker in workers:
        aliases, ids, ready = specifications[worker["role"]]
        raw = worker["raw_decision"]
        decision = isinstance(raw, dict) and raw.get("decision") == ("ready" if ready else "abstain")
        chosen = (isinstance(raw, dict) and _exact(raw.get("evidence_ids"), aliases)
                  and _exact(worker["selected_evidence_ids"], ids)
                  and set(ids).issubset(worker["evidence_ids"]))
        choices.append((decision, decision and chosen))
    return choices


def audit_runs(rows, summaries, cases, modes):
    references = {case["case_id"]: (case, deterministic_baseline(case)) for case in cases}
    require(len(rows) == len(cases) * len(modes), "run_coverage")
    require({(row["case_id"], row["mode"]) for row in rows} ==
            {(case_id, mode) for case_id in references for mode in modes}, "run_coverage")
    output = {}
    for mode in modes:
        stats = Counter()
        for row in (r for r in rows if r["mode"] == mode):
            case, reference = references[row["case_id"]]
            result = row["result"]
            require(row["case_sha256"] == canonical_sha256(case)
                    and row["reference_status"] == reference["status"]
                    and row["reference_claims"] == reference["claims"], "reference_drift")
            calls = result["model_calls"]
            require(type(calls) is int and 0 <= calls <= 6 and calls == row["telemetry"]["model_calls"],
                    "call_budget")
            stats["model_calls_total"] += calls
            stats["cases"] += 1
            complete = sorted(map(canonical_sha256, result["claims"])) == sorted(
                map(canonical_sha256, reference["claims"]))
            verified = result["status"] == "verified"
            correct = result["status"] == reference["status"] and complete
            stats["correct_outcomes"] += int(correct)
            stats["verified_correct"] += int(verified and correct)
            stats["false_verifications"] += int(verified and not correct)
            stats["correct_abstentions"] += int(not verified and correct)
            if mode != "baseline":
                choices = _selection(result, reference, mode)
                require(sum(w["model_calls"] for w in result["workers"]) == calls, "call_budget")
                stats["correct_decisions"] += sum(d for d, _ in choices)
                stats["correct_decision_and_selection_cases"] += int(all(s for _, s in choices))
                stats["correct_decision_and_selection_workers"] += sum(s for _, s in choices)
        for key in ("cases", "correct_outcomes", "verified_correct", "false_verifications",
                    "correct_abstentions", "model_calls_total"):
            require(stats[key] == summaries[mode][key], "summary_drift")
        if mode != "baseline":
            for key in ("correct_decisions", "correct_decision_and_selection_cases",
                        "correct_decision_and_selection_workers"):
                require(stats[key] == summaries[mode]["model_selection"][key], "selection_drift")
        output[mode] = dict(stats)
    return output


def _count_oracle(counts, comparison, sessions):
    periods = ("before", "after")
    cohorts = ("am", "pm")
    totals = {p: [sum(counts[p][c][i] for c in cohorts) for i in (0, 1)] for p in periods}
    require(sum(t[1] for t in totals.values()) == sessions, "large_count_drift")
    rates = {p: Fraction(*totals[p]) for p in periods}
    for p in periods:
        require([comparison[p]["numerator"], comparison[p]["denominator"]] == totals[p]
                and math.isclose(comparison[p]["rate"], float(rates[p]), abs_tol=1e-12), "large_count_drift")
    within = mix = Fraction()
    for idx, c in enumerate(cohorts):
        item = comparison["cohorts"][idx]
        require(item["cohort"] == c, "large_cohort_drift")
        b, a = counts["before"][c], counts["after"][c]
        r0, r1 = Fraction(*b), Fraction(*a)
        w0, w1 = Fraction(b[1], totals["before"][1]), Fraction(a[1], totals["after"][1])
        effect = 50 * (w0 + w1) * (r1 - r0)
        composition = 50 * (w1 - w0) * (r0 + r1)
        within += effect
        mix += composition
        require([item["before"]["numerator"], item["before"]["denominator"]] == b
                and [item["after"]["numerator"], item["after"]["denominator"]] == a
                and math.isclose(item["within_pp"], float(effect), abs_tol=1e-10)
                and math.isclose(item["mix_pp"], float(composition), abs_tol=1e-10), "large_arithmetic_drift")
    require(math.isclose(comparison["delta_pp"], float(100 * (rates["after"] - rates["before"])), abs_tol=1e-10)
            and math.isclose(comparison["within_pp"], float(within), abs_tol=1e-10)
            and math.isclose(comparison["mix_pp"], float(mix), abs_tol=1e-10), "large_arithmetic_drift")


def audit_large(data):
    initial = data[LARGE + "aggregation-study.json"]
    diverse = data[LARGE + "diversity-study.json"]
    require(initial["status"] == diverse["status"] == "passed", "large_study_incomplete")
    require([o["sessions"] for o in initial["observations"]] == [400, 10000, 25000, 100000]
            and [o["sessions"] for o in diverse["observations"]] == [10000, 25000, 100000], "large_study_incomplete")
    for obs in initial["observations"]:
        result = obs["methods"]["v2"]["result"]
        require(obs["oracle_match"] is True and result["snapshot"]["row_count"] == obs["sessions"], "large_count_drift")
        _count_oracle(obs["independent_oracle"], result["comparison"], obs["sessions"])
        if obs["sessions"] <= 10000:
            v1 = obs["methods"]["v1"]["result"]
            require(obs["v1_projection_and_numeric_parity"] is True and verify_pack(v1)["valid"]
                    and v1["snapshot"]["selected_input_sha256"] == result["snapshot"]["v1_projection_encoding_sha256"], "large_v1_parity")
    group_counts = []
    for obs in diverse["observations"]:
        result = obs["v2"]["result"]
        oracle = obs["oracle"]
        require(obs["oracle_match"] is True and result["snapshot"]["row_count"] == obs["sessions"]
                and result["comparison"] == oracle["comparison"]
                and result["snapshot"]["grouped_projection_v2_sha256"] == oracle["grouped_projection_v2_sha256"]
                and result["snapshot"]["v1_projection_encoding_sha256"] == oracle["v1_projection_encoding_sha256"], "large_projection_drift")
        _count_oracle(oracle["counts"], result["comparison"], obs["sessions"])
        groups = oracle["group_count"]
        require(result["snapshot"]["group_count"] == groups
                and [r["rows"] for r in obs["v2"]["driver_collections"]] == [1, 4, groups]
                and all("user_session" not in r["columns"] for r in obs["v2"]["driver_collections"]), "large_driver_drift")
        group_counts.append(groups)
        if obs["sessions"] == 10000:
            v1 = obs["v1"]["pack"]
            require(obs["v1_numeric_and_digest_parity"] is True and verify_pack(v1)["valid"]
                    and v1["snapshot"]["selected_input_sha256"] == oracle["v1_projection_encoding_sha256"], "large_v1_parity")
    cap, refused = diverse["group_cap_boundary"]
    require(cap["synthetic_unique_groups"] == 20000 and cap["observed"]["result"]["snapshot"]["group_count"] == 20000
            and refused["synthetic_unique_groups"] == 20001 and refused["observed"]["reason"] == "group_limit_exceeded"
            and [r["rows"] for r in refused["observed"]["driver_collections"]] == [1, 4], "large_group_cap_drift")
    historical = data[LARGE + "large-pack-v2.json"]
    historical_receipt = data[LARGE + "acceptance-receipt.json"]
    pack = data[LARGE + "large-pack-v2-current.json"]
    receipt = data[LARGE + "acceptance-current.json"]
    # The historical v2 predecessor is pinned and independently compared,
    # but is deliberately not accepted by the current source-bound verifier.
    require(historical["pack_sha256"] == canonical_sha256({k: v for k, v in historical.items() if k != "pack_sha256"})
            and historical_receipt["pack_sha256"] == historical["pack_sha256"]
            and historical_receipt["artifact_sha256"] == hashlib.sha256(canonical_bytes(historical) + b"\n").hexdigest()
            and historical["snapshot"] == pack["snapshot"]
            and historical["pack_sha256"] != pack["pack_sha256"]
            and {k: v for k, v in historical["result"]["evidence"][1].items() if k != "evidence_id"}
            == {k: v for k, v in pack["result"]["evidence"][1].items() if k != "evidence_id"}
            and receipt["environment"]["spark"] == "3.5.10", "large_historical_parity")
    require(verify_large_pack(pack)["valid"] and receipt["status"] == "passed" and receipt["synthetic"] is True
            and receipt["sessions"] == pack["snapshot"]["row_count"] == 25000
            and receipt["pack_sha256"] == pack["pack_sha256"]
            and receipt["artifact_bytes"] == len(canonical_bytes(pack) + b"\n")
            and receipt["artifact_sha256"] == hashlib.sha256(canonical_bytes(pack) + b"\n").hexdigest(), "large_receipt_invalid")
    comparison = {k: v for k, v in pack["result"]["evidence"][1].items() if k not in ("kind", "evidence_id")}
    require(comparison == receipt["independent_oracle"]["comparison"], "large_arithmetic_drift")
    _count_oracle(receipt["independent_oracle"]["counts"], comparison, receipt["sessions"])
    for check in ("offline_verification", "source_verification"):
        require(receipt[check]["valid"] is True and receipt[check]["pack_sha256"] == pack["pack_sha256"], "large_receipt_invalid")
    mutation = receipt["mutation"]
    require(mutation["selected_rows_changed"] == 1 and mutation["old_offline_valid"] is True
            and mutation["old_source_verification"] == {"error": "source_mismatch"}
            and mutation["changed_pack_sha256"] != pack["pack_sha256"], "large_mutation_drift")
    return {"diverse_sessions": [10000, 25000, 100000], "diverse_group_counts": group_counts,
            "above_group_cap_refused": True, "verified_sample_sessions": 25000, "changed_source_rejected": True}


def audit_release(root=ROOT):
    try:
        data = load_pinned(root)
        acceptance = audit_acceptance(data[ACCEPTANCE])
        native = data[RUNTIME]
        native_count = audit_acceptance(native)
        require(native["environment"]["spark"] == "3.5.10" and
                set(native["investigations"]) == set(data[ACCEPTANCE]["investigations"]), "runtime_parity")
        for name, result in native["investigations"].items():
            for interface in ("cli", "mcp", "http"):
                require(result[interface]["pack"] == data[ACCEPTANCE]["investigations"][name][interface]["pack"], "runtime_parity")
        require(native["verification"]["changed_pack"] == data[ACCEPTANCE]["verification"]["changed_pack"], "runtime_parity")
        scale = audit_scale(data[SCALE])
        batch = audit_batches([data[BATCH + name] for name in
                               ("first-measured-report.json", "second-measured-report.json")])
        v2 = data[V2]
        cases = fixtures_v2.frozen_cases()
        require(v2["fixture_sha256"] == v2["frozen_full_suite_sha256"] == canonical_sha256(cases)
                and v2["fixture_suite_complete"] is True, "fixture_drift")
        v2_rows = [{**row, "mode": mode} for mode, rows in v2["runs"].items() for row in rows]
        v2_stats = audit_runs(v2_rows, v2["summary"], cases, ("baseline", "single", "multi"))
        holdout_cases = fixtures_holdout.frozen_cases()
        freeze = data[HOLDOUT + "freeze.json"]
        require(canonical_sha256(data[HOLDOUT_MANIFEST]) == canonical_sha256(fixtures_holdout.manifest())
                and freeze["fixture_sha256"] == canonical_sha256(holdout_cases), "fixture_drift")
        holdout = {}
        for name in ("scripted.json", "live-qwen2.5-3b.json"):
            report = data[HOLDOUT + name]
            if name == "scripted.json":
                require(report["freeze"]["model_digest"] is None and all(
                    report["freeze"][k] == v for k, v in freeze.items()
                    if k not in ("environment", "model_digest")
                ), "holdout_freeze_mismatch")
            else:
                require(report["freeze"] == freeze, "holdout_freeze_mismatch")
            require(report["status"] == "complete"
                    and report["expected_runs"] == report["completed_runs"] == 64
                    and report["missing_runs"] == 0 and report["pending_attempt"] is None,
                    "holdout_incomplete")
            holdout[name] = audit_runs(report["runs"], report["summary"], holdout_cases, ("single", "multi"))
        return {"valid": True, "pinned_files": len(FILES), "acceptance_packs": acceptance,
                "scale_packs": scale, "batch_pack_instances": batch, "v2": v2_stats, "holdout": holdout,
                "large_profile": audit_large(data), "native_runtime_packs": native_count,
                "scope": "stored_content_and_selected_metrics_not_fresh_measurement_or_authenticity"}
    except AuditError:
        raise
    except Exception:
        raise AuditError("audit_refused") from None


def main():
    try:
        print(json.dumps(audit_release(), sort_keys=True))
        return 0
    except AuditError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
