#!/usr/bin/env python3
"""Offline release audit of pinned evidence, parity, fixtures and key decision metrics.

Does not rerun timed studies, Spark or models. SHA-256 pins historical bytes;
the runtime pack verifier independently checks aggregate arithmetic. The
checked-in manifest is a release pin, not a signature or proof of authorship.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from clickstream.investigation import fixtures_holdout, fixtures_v2  # noqa: E402
from clickstream.investigation.batch import verify_bundle  # noqa: E402
from clickstream.investigation.metrics import deterministic_baseline  # noqa: E402
from clickstream.investigation.packs import verify_pack  # noqa: E402
from clickstream.investigation.registry import canonical_sha256  # noqa: E402

ACCEPTANCE = "reports/evidence-packs/acceptance-2026-12-24/run.json"
SCALE = "reports/evidence-packs/scale-2026-12-24/run.json"
BATCH = "reports/evidence-packs/batch-2026-12-24/"
V2 = "reports/investigation/v2/live-qwen2.5-3b.json"
HOLDOUT = "reports/investigation/holdout-2026-12-24/"
HOLDOUT_MANIFEST = "docs/agent-holdout-manifest.json"
PINS = "reports/release-evidence-manifest.json"
FILES = frozenset([
    ACCEPTANCE, SCALE, BATCH + "first-measured-report.json", BATCH + "second-measured-report.json",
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


def audit_release(root=ROOT):
    try:
        data = load_pinned(root)
        acceptance = audit_acceptance(data[ACCEPTANCE])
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
