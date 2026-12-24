"""Portable aggregate evidence packs. Digests bind content, not authenticity.

The selected-input digest fingerprints a sorted multiset of typed metric rows,
not identifiers or the Parquet tree. Identifier uniqueness is enforced by the
loader/quality gate, not captured by that digest. The operator must keep the
local input immutable throughout a read; there is no filesystem transaction.
Abstained quality counts remain business aggregates and may be sensitive to
differencing. Malformed local input is refused; low sample sizes abstain.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import stat
from datetime import date
from fractions import Fraction
from pathlib import Path

from . import fixtures_v2
from .metrics import (
    APPROVED_QUESTION, MAX_ROWS, MIN_COHORT_SESSIONS, MIN_PERIOD_SESSIONS,
    _baseline_from_packet, evidence_packet, validate_complete_packet_claims,
)
from .registry import METRIC, canonical_sha256, definition_contract
from .spark_input import _project_features, load_session_features_case

_HASH = re.compile(r"[0-9a-f]{64}")
_EVIDENCE_ID = re.compile(r"(quality|summary|comparison):[0-9a-f]{24}")
_ISSUES = {
    "invalid_periods", "invalid_case_id", "invalid_question", "missing_rows",
    "row_limit_exceeded", "invalid_row", "invalid_session_id", "duplicate_session",
    "invalid_session_date", "outside_periods", "invalid_hour", "invalid_purchase_label",
    "invalid_purchase_count", "purchase_label_mismatch",
}


class PackError(ValueError):
    """Fixed safe failure code; never includes source data or file paths."""


def _require(condition: bool, code: str = "invalid_pack") -> None:
    if not condition:
        raise PackError(code)


def _keys(obj: object, *names: str) -> None:
    _require(type(obj) is dict and set(obj) == set(names))


def _digest(value: object) -> None:
    _require(type(value) is str and _HASH.fullmatch(value) is not None)


def _id(value: object, kind: str) -> None:
    _require(type(value) is str and _EVIDENCE_ID.fullmatch(value) is not None
             and value.startswith(kind + ":"))


def _count(value: object) -> None:
    _require(type(value) is int and 0 <= value <= MAX_ROWS)


def _close(value: object, expected: Fraction) -> None:
    _require(type(value) in (int, float) and math.isfinite(value)
             and abs(value - float(expected)) <= 1e-8, "arithmetic_mismatch")


def _calculation(source: str) -> dict:
    names = ["metrics.py", "spark_input.py", "registry.py", "packs.py"]
    if source == "synthetic":
        names.append("fixtures_v2.py")
    return {
        "metric_id": METRIC,
        "version": 1,
        "source_hashes": {
            name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in names
        },
    }


def _definition(definition: dict) -> dict:
    try:
        return definition_contract(definition)
    except Exception:
        raise PackError("invalid_definition") from None


def _fixture(fixture_id: str) -> dict:
    return next(case for case in fixtures_v2.frozen_cases() if case["case_id"] == fixture_id)


def _projection_digest(rows: list) -> str:
    """Safe even for declared invalid fixtures: retain multiplicities, no IDs."""
    _require(type(rows) is list and 0 < len(rows) <= MAX_ROWS, "invalid_projection")
    projection = []
    for row in rows:
        try:
            day = row["session_date"]
            hour, label, purchases = (row["hour_of_day"], row["purchase_in_session"], row["num_purchases"])
            _require(type(day) is str and date.fromisoformat(day).isoformat() == day,
                     "invalid_projection")
            _require(type(hour) is int and 0 <= hour <= 23 and type(label) is int
                     and label in (0, 1) and type(purchases) is int
                     and 0 <= purchases <= 2**63 - 1, "invalid_projection")
            projection.append((day, hour, label, purchases))
        except Exception:
            raise PackError("invalid_projection") from None
    return canonical_sha256(sorted(projection))


def _metadata_snapshot(project_root: Path) -> list:
    """Bounded change detection; not a transaction or file-content digest."""
    target = _project_features(project_root)
    entries = []

    def refuse_unreadable(_error: OSError) -> None:
        raise PackError("local_snapshot_unsafe")

    def record(path: Path, *, root: bool = False) -> None:
        info = path.lstat()
        _require(stat.S_ISDIR(info.st_mode) if root else
                 (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)),
                 "local_snapshot_unsafe")
        entries.append((str(path.relative_to(target)), info.st_dev, info.st_ino,
                        info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode))
        _require(len(entries) <= MAX_ROWS + 1, "local_snapshot_unsafe")

    record(target, root=True)
    for current, dirs, files in os.walk(target, followlinks=False, onerror=refuse_unreadable):
        for name in sorted((*dirs, *files)):
            record(Path(current) / name)
    return sorted(entries)


def build_pack(definition: dict, *, project_root: Path, spark=None) -> dict:
    """Evaluate one approved definition without model dispatch or raw exports."""
    try:
        contract = _definition(definition)
        source = contract["source"]
        if source == "synthetic":
            case = _fixture(contract["fixture_id"])
        else:
            _require(spark is not None, "local_spark_required")
            config = spark.sparkContext.getConf()
            _require(config.get("spark.driver.host", "") in ("127.0.0.1", "localhost")
                     and config.get("spark.driver.bindAddress", "") == "127.0.0.1",
                     "loopback_spark_required")
            pre = _metadata_snapshot(project_root)
            case = load_session_features_case(
                spark, project_root=project_root, case_id="local-session-features",
                periods=contract["periods"],
            )
            _require(pre == _metadata_snapshot(project_root), "local_snapshot_changed")
        snapshot = {
            "kind": source,
            "row_count": len(case["rows"]),
            "selected_input_sha256": _projection_digest(case["rows"]),
        }
        packet = evidence_packet(case)
        baseline = _baseline_from_packet(packet)
        quality, comparison = packet["evidence"][0], packet["evidence"][-1]
        if baseline["status"] == "abstained":
            comparison = {key: comparison[key] for key in ("evidence_id", "kind", "status", "reason")}
        result = {
            "case_id": packet["case_id"], "source": source, "mode": "baseline",
            "question": packet["question"], "periods": case["periods"],
            **baseline, "evidence": [quality, comparison],
        }
        pack = {
            "schema_version": 1, "definition": contract,
            "definition_sha256": canonical_sha256(contract),
            "snapshot": snapshot, "calculation": _calculation(source), "result": result,
        }
        pack["pack_sha256"] = canonical_sha256(pack)
        verify_pack(pack)
        return pack
    except PackError:
        raise
    except Exception:
        raise PackError("pack_build_failed") from None


def _verify_quality(quality: dict, snapshot: dict) -> None:
    _keys(quality, "evidence_id", "kind", "valid", "issues", "row_count", "in_window_count", "cohort_counts")
    _id(quality["evidence_id"], "quality")
    _require(quality["kind"] == "quality" and type(quality["valid"]) is bool)
    issues = quality["issues"]
    _require(type(issues) is dict and set(issues) <= _ISSUES)
    for count in issues.values():
        _count(count)
        _require(count > 0)
    _require(quality["valid"] == (not issues))
    _count(quality["row_count"])
    _count(quality["in_window_count"])
    _require(0 <= quality["in_window_count"] <= quality["row_count"] == snapshot["row_count"])
    counts = quality["cohort_counts"]
    _keys(counts, "before", "after")
    for group in counts.values():
        _keys(group, "am", "pm")
        for count in group.values():
            _count(count)
    total = sum(v for group in counts.values() for v in group.values())
    _require(total <= quality["in_window_count"])
    if quality["valid"]:
        _require(total == quality["in_window_count"] == quality["row_count"])


def _summary(summary: dict, periods: dict, period: str, cohort: str, denominator: int) -> Fraction:
    _keys(summary, "evidence_id", "kind", "period", "cohort", "status", "reason", "window",
          "numerator", "denominator", "rate")
    _id(summary["evidence_id"], "summary")
    _require(summary["kind"] == "summary" and summary["period"] == period
             and summary["cohort"] == cohort and summary["window"] == periods[period]
             and summary["status"] == "verified" and summary["reason"] is None)
    _count(summary["numerator"])
    _count(summary["denominator"])
    _require(summary["denominator"] == denominator and summary["numerator"] <= denominator
             and denominator >= (MIN_PERIOD_SESSIONS if cohort == "all" else MIN_COHORT_SESSIONS))
    rate = Fraction(summary["numerator"], denominator)
    _close(summary["rate"], rate)
    return rate


def _verify_comparison(result: dict, quality: dict, comp: dict) -> None:
    _id(comp["evidence_id"], "comparison")
    _require(comp["kind"] == "comparison" and comp["status"] == result["status"]
             and comp["reason"] == result["reason"])
    counts = quality["cohort_counts"]
    sufficient = all(sum(v.values()) >= MIN_PERIOD_SESSIONS
                     and min(v.values()) >= MIN_COHORT_SESSIONS for v in counts.values())
    expected_reason = ("invalid_data" if not quality["valid"] else
                       "insufficient_sessions" if not sufficient else None)
    _require(result["reason"] == expected_reason)
    if result["status"] == "abstained":
        _keys(comp, "evidence_id", "kind", "status", "reason")
        _require(expected_reason is not None)
        return
    _require(result["status"] == "verified" and expected_reason is None)
    _keys(comp, "evidence_id", "kind", "status", "reason", "before", "after",
          "delta_pp", "cohorts", "within_pp", "mix_pp")
    periods = result["periods"]
    totals = {p: sum(counts[p].values()) for p in ("before", "after")}
    rates = {p: _summary(comp[p], periods, p, "all", totals[p]) for p in totals}
    _require(type(comp["cohorts"]) is list and len(comp["cohorts"]) == 2)
    within = mix = Fraction(0)
    numerators = {"before": 0, "after": 0}
    summary_ids = {comp[p]["evidence_id"] for p in totals}
    for cohort, entry in zip(("am", "pm"), comp["cohorts"]):
        _keys(entry, "cohort", "before", "after", "delta_pp", "within_pp", "mix_pp")
        _require(entry["cohort"] == cohort)
        rb, ra = (_summary(entry[p], periods, p, cohort, counts[p][cohort])
                  for p in ("before", "after"))
        for p in totals:
            numerators[p] += entry[p]["numerator"]
            summary_ids.add(entry[p]["evidence_id"])
        wb, wa = (Fraction(counts[p][cohort], totals[p]) for p in ("before", "after"))
        delta = 100 * (ra - rb)
        w = (wb + wa) * delta / 2
        m = 100 * (rb + ra) * (wa - wb) / 2
        _close(entry["delta_pp"], delta)
        _close(entry["within_pp"], w)
        _close(entry["mix_pp"], m)
        within += w
        mix += m
    _require(len(summary_ids) == 6)
    _require(all(numerators[p] == comp[p]["numerator"] for p in totals), "arithmetic_mismatch")
    delta = 100 * (rates["after"] - rates["before"])
    _close(comp["delta_pp"], delta)
    _close(comp["within_pp"], within)
    _close(comp["mix_pp"], mix)
    _require(delta == within + mix, "arithmetic_mismatch")


def verify_pack(pack: dict, *, expected_pack_sha256: str | None = None) -> dict:
    """Check structure, content digest, current source versions and arithmetic.

    A self-consistent aggregate pack is not proof of original data or author.
    Use verify_source to recompute against the selected local source.
    """
    try:
        _keys(pack, "schema_version", "definition", "definition_sha256", "snapshot",
              "calculation", "result", "pack_sha256")
        _require(type(pack["schema_version"]) is int and pack["schema_version"] == 1)
        _digest(pack["pack_sha256"])
        _digest(pack["definition_sha256"])
        _require(canonical_sha256({k: v for k, v in pack.items() if k != "pack_sha256"})
                 == pack["pack_sha256"], "pack_digest_mismatch")
        if expected_pack_sha256 is not None:
            _digest(expected_pack_sha256)
            _require(pack["pack_sha256"] == expected_pack_sha256, "expected_digest_mismatch")
        contract = _definition(pack["definition"])
        _require(contract == pack["definition"] and canonical_sha256(contract)
                 == pack["definition_sha256"], "definition_digest_mismatch")
        source = contract["source"]
        calculation = pack["calculation"]
        _require(type(calculation.get("version")) is int and
                 calculation == _calculation(source), "calculation_mismatch")
        snapshot = pack["snapshot"]
        _keys(snapshot, "kind", "row_count", "selected_input_sha256")
        _digest(snapshot["selected_input_sha256"])
        _count(snapshot["row_count"])
        _require(snapshot["kind"] == source and snapshot["row_count"] > 0)
        result = pack["result"]
        _keys(result, "case_id", "source", "mode", "question", "periods", "status",
              "reason", "claims", "evidence")
        case_id = contract["fixture_id"] if source == "synthetic" else "local-session-features"
        periods = _fixture(case_id)["periods"] if source == "synthetic" else contract["periods"]
        _require(result["case_id"] == case_id and result["source"] == source
                 and result["mode"] == "baseline" and result["question"] == APPROVED_QUESTION
                 and result["periods"] == periods and result["status"] in ("verified", "abstained"))
        _require(type(result["evidence"]) is list and len(result["evidence"]) == 2)
        quality, comp = result["evidence"]
        _verify_quality(quality, snapshot)
        _verify_comparison(result, quality, comp)
        _require(validate_complete_packet_claims({"evidence": result["evidence"]},
                                                result["claims"])["valid"], "claim_mismatch")
        return {"valid": True, "verification": "offline", "pack_sha256": pack["pack_sha256"]}
    except PackError:
        raise
    except Exception:
        raise PackError("invalid_pack") from None


def verify_source(pack: dict, definition: dict, project_root: Path, spark=None) -> dict:
    """Recompute from the approved source; no authentication guarantee."""
    verify_pack(pack)
    recomputed = build_pack(definition, project_root=project_root, spark=spark)
    _require(recomputed["pack_sha256"] == pack["pack_sha256"], "source_mismatch")
    return {"valid": True, "verification": "source", "pack_sha256": pack["pack_sha256"]}
