"""Experimental, operator-only larger Parquet evidence pack (schema version 2).

Not wire-equivalent to a v1 pack; no default registry, HTTP, MCP or CSV changes.
Offline verification checks strict schema, content digests and independent
rational arithmetic over four aggregate cells. A digest is not authenticity;
only source-aware recomputation verifies the selected analytical projection.
"""
from __future__ import annotations

from fractions import Fraction
import hashlib
from pathlib import Path
import re
from typing import Any

from .metrics import APPROVED_QUESTION
from .registry import METRIC, canonical_bytes, canonical_sha256, definition_contract
from .spark_aggregation_v2 import (
    MAX_FILES, MAX_GROUPS, MAX_SCAN_BYTES, MAX_SELECTED_ROWS, AggregationError, aggregate,
)

SCHEMA_VERSION = 2
PROFILE = "experimental_spark_aggregation_v2"
MAX_PACK_BYTES = 64 * 1024
_PERIODS = ("before", "after")
_COHORTS = ("am", "pm")
_HASH = re.compile(r"[a-f0-9]{64}", re.ASCII)
_MODE = "spark_grouped_baseline"
_CASE = "local-session-features-large"
_LIMITS = {
    "max_selected_rows": MAX_SELECTED_ROWS,
    "max_groups": MAX_GROUPS,
    "max_files": MAX_FILES,
    "max_physical_scan_bytes": MAX_SCAN_BYTES,
}
_AGGREGATION_CODES = frozenset({
    "invalid_limits", "invalid_periods", "local_spark_required", "scan_file_limit",
    "scan_byte_limit", "source_snapshot_refused", "source_snapshot_changed",
    "session_features_schema_invalid", "row_limit_exceeded", "no_selected_sessions",
    "invalid_session_id", "duplicate_session", "invalid_session_date", "invalid_hour",
    "invalid_purchase_label", "invalid_purchase_count", "purchase_label_mismatch",
    "group_count_mismatch", "row_count_mismatch", "group_limit_exceeded",
    "aggregate_projection_mismatch", "session_features_read_failed",
    "session_features_cleanup_failed", "arithmetic_mismatch", "invalid_group",
    "duplicate_group", "invalid_counts",
})


class LargePackError(ValueError):
    """Fixed refusal code; excludes input data, raw IDs and filesystem paths."""


def _require(condition: bool, code: str = "invalid_large_pack") -> None:
    if not condition:
        raise LargePackError(code)


def _keys(value: object, *fields: str) -> None:
    _require(type(value) is dict and set(value) == set(fields))


def _digest(value: object) -> None:
    _require(type(value) is str and _HASH.fullmatch(value) is not None, "invalid_digest")


def _count(value: object, *, cap: int = MAX_SELECTED_ROWS) -> None:
    _require(type(value) is int and 0 <= value <= cap, "invalid_count")


def _same(actual: Any, expected: Any, code: str = "invalid_large_pack") -> None:
    # Canonical comparison distinguishes JSON bool/int/float and exact sequences.
    _require(canonical_bytes(actual) == canonical_bytes(expected), code)


def _definition(value: object) -> dict:
    try:
        contract = definition_contract(value)
    except Exception:
        raise LargePackError("invalid_definition") from None
    _require(contract["source"] == "local_session_features", "local_definition_required")
    return contract


def _calculation() -> dict:
    names = ("large_packs.py", "spark_aggregation_v2.py", "local_runtime.py",
             "packs.py", "spark_input.py", "registry.py", "metrics.py")
    return {
        "metric_id": METRIC, "profile": PROFILE, "version": SCHEMA_VERSION,
        "source_hashes": {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
                          for name in names},
    }


def _snapshot(fingerprints: dict) -> dict:
    return {"kind": "local_session_features",
            "row_count": fingerprints["row_count"], "group_count": fingerprints["group_count"],
            "projection_encoding": "v1_repeated_json_array",
            "selected_input_sha256": fingerprints["v1_projection_encoding_sha256"],
            "grouped_projection_v2_sha256": fingerprints["grouped_projection_v2_sha256"],
            "bounds": dict(_LIMITS)}


def _evidence_id(kind: str, definition_hash: str, snapshot: dict, body: dict) -> str:
    payload = {"profile": PROFILE, "definition_sha256": definition_hash,
               "snapshot": snapshot, "kind": kind, "body": body}
    return "large-" + kind + ":" + canonical_sha256(payload)[:24]


def _bind(kind: str, definition_hash: str, snapshot: dict, body: dict) -> dict:
    return {"evidence_id": _evidence_id(kind, definition_hash, snapshot, body), **body}


def _claims(quality: dict, comparison: dict) -> list:
    """Fixed ordered claim projection. Numeric facts always cite comparison."""
    qid, cid = quality["evidence_id"], comparison["evidence_id"]
    result = [
        {"evidence_id": qid, "field": "valid", "value": quality["valid"]},
        {"evidence_id": cid, "field": "status", "value": comparison["status"]},
    ]
    if comparison["status"] == "verified":
        for period in _PERIODS:
            result.extend({"evidence_id": cid, "field": f"{period}.{field}",
                           "value": comparison[period][field]}
                          for field in ("numerator", "denominator", "rate"))
        result.extend({"evidence_id": cid, "field": field, "value": comparison[field]}
                      for field in ("delta_pp", "within_pp", "mix_pp"))
        result.extend({"evidence_id": cid, "field": f"cohorts.{i}.delta_pp",
                       "value": cohort["delta_pp"]}
                      for i, cohort in enumerate(comparison["cohorts"]))
    return result


def _assemble(contract: dict, computed: dict) -> dict:
    """Build the public aggregate-only wire object from trusted result fields."""
    definition_hash = canonical_sha256(contract)
    snapshot = _snapshot(computed["snapshot"])
    quality = _bind("quality", definition_hash, snapshot, {
        "kind": "quality", "valid": True, "issues": {},
        "row_count": snapshot["row_count"], "in_window_count": snapshot["row_count"],
        "cohort_counts": computed["quality"]["cohort_counts"],
    })
    comparison = _bind("comparison", definition_hash, snapshot, {
        "kind": "comparison", **computed["comparison"],
    })
    result = {
        "case_id": _CASE, "source": "local_session_features", "mode": _MODE,
        "question": APPROVED_QUESTION, "periods": contract["periods"],
        "status": comparison["status"], "reason": comparison["reason"],
        "claims": _claims(quality, comparison), "evidence": [quality, comparison],
    }
    pack = {"schema_version": SCHEMA_VERSION, "profile": PROFILE,
            "definition": contract, "definition_sha256": definition_hash,
            "calculation": _calculation(), "snapshot": snapshot, "result": result}
    pack["pack_sha256"] = canonical_sha256(pack)
    verify_large_pack(pack)
    return pack


def build_large_pack(definition: dict, *, project_root: Path, spark: Any) -> dict:
    """Run only a validated registered local investigation; refuse bad input."""
    contract = _definition(definition)
    _require(spark is not None, "local_spark_required")
    try:
        computed = aggregate(spark, project_root=project_root, periods=contract["periods"])
        _require(computed["profile"] == PROFILE and computed["metric"] == METRIC
                 and computed["quality"]["valid"] is True
                 and computed["periods"] == contract["periods"], "invalid_calculation")
        return _assemble(contract, computed)
    except AggregationError as exc:
        code = str(exc)
        raise LargePackError(code if code in _AGGREGATION_CODES else "large_pack_build_failed") from None
    except LargePackError:
        raise
    except Exception:
        raise LargePackError("large_pack_build_failed") from None


def _verify_snapshot(snapshot: dict) -> None:
    _keys(snapshot, "kind", "row_count", "group_count", "projection_encoding",
          "selected_input_sha256", "grouped_projection_v2_sha256", "bounds")
    _require(snapshot["kind"] == "local_session_features"
             and snapshot["projection_encoding"] == "v1_repeated_json_array")
    _count(snapshot["row_count"])
    _count(snapshot["group_count"], cap=MAX_GROUPS)
    _require(0 < snapshot["group_count"] <= snapshot["row_count"], "invalid_group_count")
    _digest(snapshot["selected_input_sha256"])
    _digest(snapshot["grouped_projection_v2_sha256"])
    _same(snapshot["bounds"], _LIMITS, "unsupported_bounds")


def _verify_evidence_id(record: dict, kind: str, definition_hash: str, snapshot: dict) -> None:
    body = {key: value for key, value in record.items() if key != "evidence_id"}
    _require(record["evidence_id"] == _evidence_id(kind, definition_hash, snapshot, body),
             "evidence_id_mismatch")


def _verify_quality(quality: dict, snapshot: dict) -> dict:
    _keys(quality, "evidence_id", "kind", "valid", "issues", "row_count",
          "in_window_count", "cohort_counts")
    _require(quality["kind"] == "quality" and quality["valid"] is True,
             "quality_mismatch")
    _same(quality["issues"], {}, "quality_mismatch")
    for field in ("row_count", "in_window_count"):
        _count(quality[field])
        _require(quality[field] == snapshot["row_count"], "quality_mismatch")
    counts = quality["cohort_counts"]
    _keys(counts, *_PERIODS)
    for period in _PERIODS:
        _keys(counts[period], *_COHORTS)
        for value in counts[period].values():
            _count(value)
    _require(sum(v for p in counts.values() for v in p.values()) == snapshot["row_count"],
             "row_count_mismatch")
    return counts


def _number(value: object, expected: Fraction) -> None:
    # Calculate emits Python float(Fraction); exact canonical representation
    # (including float vs int/-0.0) is part of this source-bound profile.
    _require(type(value) is float, "arithmetic_mismatch")
    _same(value, float(expected), "arithmetic_mismatch")


def _summary(summary: dict, denominator: int) -> Fraction:
    _keys(summary, "numerator", "denominator", "rate")
    _count(summary["numerator"])
    _count(summary["denominator"])
    _require(summary["denominator"] == denominator and denominator > 0
             and summary["numerator"] <= denominator, "arithmetic_mismatch")
    rate = Fraction(summary["numerator"], denominator)
    _number(summary["rate"], rate)
    return rate


def _verify_comparison(comparison: dict, counts: dict) -> None:
    """Independently verify from four constituent cells, not aggregate/calculate."""
    totals = {p: sum(counts[p].values()) for p in _PERIODS}
    sufficient = all(totals[p] >= 20 and all(counts[p][c] >= 10 for c in _COHORTS)
                     for p in _PERIODS)
    if not sufficient:
        _keys(comparison, "evidence_id", "kind", "status", "reason")
        _require(comparison["kind"] == "comparison" and comparison["status"] == "abstained"
                 and comparison["reason"] == "insufficient_sessions", "abstention_mismatch")
        return
    _keys(comparison, "evidence_id", "kind", "status", "reason", "before", "after",
          "cohorts", "delta_pp", "within_pp", "mix_pp")
    _require(comparison["kind"] == "comparison" and comparison["status"] == "verified"
             and comparison["reason"] is None, "verification_status_mismatch")
    rates = {p: _summary(comparison[p], totals[p]) for p in _PERIODS}
    cohorts = comparison["cohorts"]
    _require(type(cohorts) is list and len(cohorts) == 2, "cohort_mismatch")
    numerators = {p: 0 for p in _PERIODS}
    within = mix = Fraction()
    for cohort, item in zip(_COHORTS, cohorts, strict=True):
        _keys(item, "cohort", "before", "after", "delta_pp", "within_pp", "mix_pp")
        _require(item["cohort"] == cohort, "cohort_mismatch")
        before = _summary(item["before"], counts["before"][cohort])
        after = _summary(item["after"], counts["after"][cohort])
        for period in _PERIODS:
            numerators[period] += item[period]["numerator"]
        share_before = Fraction(counts["before"][cohort], totals["before"])
        share_after = Fraction(counts["after"][cohort], totals["after"])
        # Symmetric decomposition in percentage points; no causal claims.
        change = 100 * (after - before)
        effect = 50 * (share_before + share_after) * (after - before)
        composition = 50 * (share_after - share_before) * (before + after)
        _number(item["delta_pp"], change)
        _number(item["within_pp"], effect)
        _number(item["mix_pp"], composition)
        within += effect
        mix += composition
    _require(all(numerators[p] == comparison[p]["numerator"] for p in _PERIODS),
             "arithmetic_mismatch")
    delta = 100 * (rates["after"] - rates["before"])
    _require(delta == within + mix, "arithmetic_mismatch")
    _number(comparison["delta_pp"], delta)
    _number(comparison["within_pp"], within)
    _number(comparison["mix_pp"], mix)


def verify_large_pack(pack: dict, *, expected_pack_sha256: str | None = None) -> dict:
    """Strict offline consistency verifier. Does not read data or invoke Spark."""
    try:
        _keys(pack, "schema_version", "profile", "definition", "definition_sha256",
              "calculation", "snapshot", "result", "pack_sha256")
        _require(len(canonical_bytes(pack)) + 1 <= MAX_PACK_BYTES, "pack_too_large")
        _require(type(pack["schema_version"]) is int and pack["schema_version"] == SCHEMA_VERSION
                 and pack["profile"] == PROFILE, "unsupported_profile")
        _digest(pack["pack_sha256"])
        _digest(pack["definition_sha256"])
        _require(pack["pack_sha256"] == canonical_sha256({k: v for k, v in pack.items() if k != "pack_sha256"}),
                 "pack_digest_mismatch")
        if expected_pack_sha256 is not None:
            _digest(expected_pack_sha256)
            _require(expected_pack_sha256 == pack["pack_sha256"], "expected_digest_mismatch")
        contract = _definition(pack["definition"])
        _same(contract, pack["definition"], "definition_mismatch")
        _require(pack["definition_sha256"] == canonical_sha256(contract), "definition_digest_mismatch")
        _same(pack["calculation"], _calculation(), "calculation_mismatch")
        snapshot = pack["snapshot"]
        _verify_snapshot(snapshot)
        result = pack["result"]
        _keys(result, "case_id", "source", "mode", "question", "periods", "status", "reason",
              "claims", "evidence")
        _require(result["case_id"] == _CASE and result["source"] == "local_session_features"
                 and result["mode"] == _MODE and result["question"] == APPROVED_QUESTION)
        _keys(result["periods"], *_PERIODS)
        _require(all(type(bounds) is list for bounds in result["periods"].values()), "definition_mismatch")
        _same(result["periods"], contract["periods"], "definition_mismatch")
        _require(type(result["evidence"]) is list and len(result["evidence"]) == 2)
        _require(type(result["claims"]) is list and 2 <= len(result["claims"]) <= 13, "claim_mismatch")
        for claim in result["claims"]:
            _keys(claim, "evidence_id", "field", "value")
        quality, comparison = result["evidence"]
        counts = _verify_quality(quality, snapshot)
        _verify_comparison(comparison, counts)
        # Distinct dates/windows and AM/PM cells cannot share a typed projection
        # group. For verified cells, converted and nonconverted labels also
        # require separate groups. This lower bound is independently inferable
        # from published counts, even though the full histogram stays private.
        minimum_groups = sum(value > 0 for cells in counts.values() for value in cells.values())
        if comparison["status"] == "verified":
            minimum_groups = sum(
                int(item[period]["numerator"] > 0)
                + int(item[period]["numerator"] < item[period]["denominator"])
                for item in comparison["cohorts"] for period in _PERIODS
            )
        _require(snapshot["group_count"] >= minimum_groups, "group_count_mismatch")
        _verify_evidence_id(quality, "quality", pack["definition_sha256"], snapshot)
        _verify_evidence_id(comparison, "comparison", pack["definition_sha256"], snapshot)
        _require(result["status"] == comparison["status"] and result["reason"] == comparison["reason"],
                 "result_status_mismatch")
        _same(result["claims"], _claims(quality, comparison), "claim_mismatch")
        return {"valid": True, "verification": "offline", "pack_sha256": pack["pack_sha256"]}
    except LargePackError:
        raise
    except Exception:
        raise LargePackError("invalid_large_pack") from None


def verify_large_source(pack: dict, definition: dict, project_root: Path, spark: Any) -> dict:
    """Rebuild the same approved definition against the current immutable input."""
    verify_large_pack(pack)
    contract = _definition(definition)
    _same(contract, pack["definition"], "definition_mismatch")
    actual = build_large_pack(contract, project_root=project_root, spark=spark)
    _require(actual["pack_sha256"] == pack["pack_sha256"], "source_mismatch")
    return {"valid": True, "verification": "source", "pack_sha256": pack["pack_sha256"]}
