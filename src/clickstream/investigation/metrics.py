"""Read-only session conversion evidence for the agent investigation.

The data contract is deliberately smaller than the Spark export: the caller
projects user_session to an opaque session_id and supplies only the columns
needed for a session-level conversion denominator. No query or expression from
an agent is ever executed here.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date
from typing import Any, TypedDict

MAX_ROWS = 10_000
MIN_PERIOD_SESSIONS = 20
MIN_COHORT_SESSIONS = 10
COHORTS = ("am", "pm")
PERIODS = ("before", "after")
NUMERIC_TOLERANCE = 1e-8
CASE_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}")
APPROVED_QUESTION = (
    "Compare the conversion rates for the two periods. What changed in AM and PM, "
    "and how much is explained by the traffic mix?"
)


class SessionRow(TypedDict):
    session_id: str
    session_date: str
    hour_of_day: int
    purchase_in_session: int
    num_purchases: int


class Case(TypedDict):
    case_id: str
    periods: dict[str, list[str]]
    rows: list[SessionRow]
    question: str


class Claim(TypedDict):
    evidence_id: str
    field: str
    value: int | float | bool | str


def _digest(obj: object) -> str:
    # Input is JSON data; reject exotic types at the contract boundary.
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _case_digest(case: dict[str, Any]) -> str:
    # A content-bound ID is independent of evidence tool call order; row order
    # is intentionally part of the frozen input snapshot.
    try:
        return _digest(case)
    except (TypeError, ValueError):
        # Bad input must still get a quality record, not crash into the caller.
        return _digest({"invalid_case": True})


def valid_case_id(value: object) -> bool:
    return isinstance(value, str) and CASE_ID_PATTERN.fullmatch(value) is not None


def valid_question(value: object) -> bool:
    return isinstance(value, str) and value == APPROVED_QUESTION


def _safe_case_id(case: dict[str, Any]) -> str:
    value = case.get("case_id")
    return value if valid_case_id(value) else f"invalid-{_case_digest(case)[:24]}"


def _evidence_id(case: dict[str, Any], kind: str, *selectors: str) -> str:
    return f"{kind}:{_digest([_case_digest(case), kind, *selectors])[:24]}"


def _parse_iso(value: object) -> date:
    if not isinstance(value, str):
        raise ValueError("date must be a string")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("date must use YYYY-MM-DD")
    return parsed


def _windows(case: dict[str, Any]) -> dict[str, tuple[date, date]]:
    windows = case.get("periods")
    if not isinstance(windows, dict) or set(windows) != set(PERIODS):
        raise ValueError("expected before and after windows")
    result = {}
    for period in PERIODS:
        bounds = windows[period]
        if not isinstance(bounds, list) or len(bounds) != 2:
            raise ValueError("period must contain start and end")
        start, end = map(_parse_iso, bounds)
        if start > end:
            raise ValueError("invalid period window")
        result[period] = (start, end)
    if result["before"][1] >= result["after"][0]:
        raise ValueError("windows must be chronological and disjoint")
    return result


def _period_for(day: date, windows: dict[str, tuple[date, date]]) -> str | None:
    for name in PERIODS:
        start, end = windows[name]
        if start <= day <= end:
            return name
    return None


def read_quality(case: Case | dict[str, Any]) -> dict[str, Any]:
    """Return sanitized quality counts; never echo row contents or labels."""
    issues: dict[str, int] = {}
    def issue(code: str) -> None:
        issues[code] = issues.get(code, 0) + 1

    try:
        windows = _windows(case)
    except (ValueError, TypeError):
        issue("invalid_periods")
        windows = {}
    if not valid_case_id(case.get("case_id")):
        issue("invalid_case_id")
    if not valid_question(case.get("question")):
        issue("invalid_question")

    rows = case.get("rows")
    row_count = len(rows) if isinstance(rows, list) else 0
    in_window_count = 0
    counts = {p: {c: 0 for c in COHORTS} for p in PERIODS}
    if not isinstance(rows, list) or not rows:
        issue("missing_rows")
    elif row_count > MAX_ROWS:
        issue("row_limit_exceeded")
    else:
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, dict):
                issue("invalid_row")
                continue
            sid = row.get("session_id")
            duplicate = False
            if not isinstance(sid, str) or not sid:
                issue("invalid_session_id")
            else:
                duplicate = sid in seen
                if duplicate:
                    issue("duplicate_session")
                seen.add(sid)
            try:
                day = _parse_iso(row.get("session_date"))
            except (TypeError, ValueError):
                issue("invalid_session_date")
                day = None
            period = _period_for(day, windows) if day is not None and windows else None
            if day is not None and windows and period is None:
                issue("outside_periods")
            if period is not None:
                in_window_count += 1
            hour = row.get("hour_of_day")
            hour_valid = type(hour) is int and 0 <= hour <= 23
            if not hour_valid:
                issue("invalid_hour")
            label = row.get("purchase_in_session")
            purchases = row.get("num_purchases")
            label_valid = type(label) is int and label in (0, 1)
            count_valid = type(purchases) is int and purchases >= 0
            if not label_valid:
                issue("invalid_purchase_label")
            if not count_valid:
                issue("invalid_purchase_count")
            if label_valid and count_valid and label != int(purchases > 0):
                issue("purchase_label_mismatch")
            if period and hour_valid and isinstance(sid, str) and sid and not duplicate:
                counts[period]["am" if hour < 12 else "pm"] += 1
    return {
        "evidence_id": _evidence_id(case, "quality"),
        "kind": "quality",
        "valid": not issues,
        "issues": dict(sorted(issues.items())),
        "row_count": row_count,
        "in_window_count": in_window_count,
        "cohort_counts": counts,
    }


def _summary(case: dict[str, Any], quality: dict[str, Any], period: str, cohort: str) -> dict[str, Any]:
    result = {
        "evidence_id": _evidence_id(case, "summary", period, cohort),
        "kind": "summary",
        "period": period,
        "cohort": cohort,
        "status": "abstained",
        "reason": "invalid_data",
        "window": None,
        "numerator": None,
        "denominator": None,
        "rate": None,
    }
    if not quality["valid"]:
        return result
    start, end = _windows(case)[period]
    result["window"] = [start.isoformat(), end.isoformat()]
    rows = [
        row for row in case["rows"]
        if start <= _parse_iso(row["session_date"]) <= end
        and (cohort == "all" or ("am" if row["hour_of_day"] < 12 else "pm") == cohort)
    ]
    n = len(rows)
    converted = sum(row["purchase_in_session"] for row in rows)
    minimum = MIN_PERIOD_SESSIONS if cohort == "all" else MIN_COHORT_SESSIONS
    result.update(
        numerator=converted,
        denominator=n,
        rate=converted / n if n else None,
        status="verified" if n >= minimum else "abstained",
        reason=None if n >= minimum else "insufficient_sessions",
    )
    return result


def read_summary(case: Case | dict[str, Any], period: str, cohort: str = "all") -> dict[str, Any]:
    """Return conversion counts and rate for an explicitly allowed slice."""
    if period not in PERIODS or cohort not in ("all", *COHORTS):
        raise ValueError("unsupported period/cohort")
    return _summary(case, read_quality(case), period, cohort)


def _comparison(case: dict[str, Any], quality: dict[str, Any], summaries: dict[tuple[str, str], dict[str, Any]]) -> dict[str, Any]:
    before, after = (summaries[(period, "all")] for period in PERIODS)
    result = {
        "evidence_id": _evidence_id(case, "comparison"),
        "kind": "comparison",
        "status": "abstained",
        "reason": "invalid_data",
        "before": before,
        "after": after,
        "delta_pp": None,
        "cohorts": [],
        "within_pp": None,
        "mix_pp": None,
    }
    if not quality["valid"]:
        return result
    if any(summary["status"] != "verified" for summary in summaries.values()):
        result["reason"] = "insufficient_sessions"
        return result
    # Symmetric (midpoint) decomposition:
    # p1*r1-p0*r0 = mean(p0,p1)*(r1-r0) + mean(r0,r1)*(p1-p0).
    # Cohort contributions sum to the observed aggregate percentage-point
    # difference, including when a changing traffic mix hides cohort drops.
    # This is arithmetic attribution, not an estimate of causal effects.
    cohorts = []
    for cohort in COHORTS:
        b, a = (summaries[(p, cohort)] for p in PERIODS)
        p0, p1 = b["denominator"] / before["denominator"], a["denominator"] / after["denominator"]
        r0, r1 = b["rate"], a["rate"]
        cohorts.append({
            "cohort": cohort,
            "before": b,
            "after": a,
            "delta_pp": 100 * (r1 - r0),
            "within_pp": 100 * ((p0 + p1) / 2) * (r1 - r0),
            "mix_pp": 100 * ((r0 + r1) / 2) * (p1 - p0),
        })
    result.update(
        status="verified",
        reason=None,
        delta_pp=100 * (after["rate"] - before["rate"]),
        cohorts=cohorts,
        within_pp=math.fsum(item["within_pp"] for item in cohorts),
        mix_pp=math.fsum(item["mix_pp"] for item in cohorts),
    )
    return result


def compare_rates(case: Case | dict[str, Any]) -> dict[str, Any]:
    quality = read_quality(case)
    summaries = {(p, c): _summary(case, quality, p, c) for c in ("all", *COHORTS) for p in PERIODS}
    return _comparison(case, quality, summaries)


def evidence_packet(case: Case | dict[str, Any]) -> dict[str, Any]:
    """Authoritative aggregate-only packet; no raw identifiers, labels or question.

    Only the approved comparison question is supported. Invalid metadata
    appears as a quality issue, never as arbitrary text in an agent prompt.
    Callers should reject invalid_case_id or invalid_question before dispatch.
    """
    quality = read_quality(case)
    summaries = {(p, c): _summary(case, quality, p, c) for c in ("all", *COHORTS) for p in PERIODS}
    comparison = _comparison(case, quality, summaries)
    return {
        "case_id": _safe_case_id(case),
        "question": APPROVED_QUESTION,
        "evidence": [quality, *summaries.values(), comparison],
    }


def _allowed_fields(record: dict[str, Any]) -> dict[str, Any]:
    kind = record.get("kind")
    if kind == "quality":
        return {key: record[key] for key in ("valid", "row_count", "in_window_count")}
    if kind == "summary":
        # Status may always be cited. An unsupported estimate must not become
        # a reported factual conversion rate from an abstained summary.
        result = {"status": record["status"]}
        if record["status"] == "verified":
            result.update({k: record[k] for k in ("numerator", "denominator", "rate")})
        return result
    if kind == "comparison":
        result = {"status": record["status"]}
        if record["status"] == "verified":
            result.update({k: record[k] for k in ("delta_pp", "within_pp", "mix_pp")})
            for p in PERIODS:
                result.update({f"{p}.{k}": record[p][k] for k in ("numerator", "denominator", "rate")})
            for i, cohort in enumerate(record["cohorts"]):
                result.update({
                    f"cohorts.{i}.{k}": cohort[k]
                    for k in ("delta_pp", "within_pp", "mix_pp")
                })
                for p in PERIODS:
                    result.update({
                        f"cohorts.{i}.{p}.{k}": cohort[p][k]
                        for k in ("numerator", "denominator", "rate")
                    })
        return result
    return {}


def _matches(expected: Any, actual: Any) -> bool:
    if type(expected) is bool or isinstance(expected, str):
        return type(actual) is type(expected) and actual == expected
    if type(expected) is int:
        return type(actual) is int and actual == expected
    if type(expected) is float:
        if type(actual) not in (float, int):
            return False
        # A hostile Python integer may overflow the float conversion inside
        # isfinite/isclose. Reject, rather than crashing an evidence gate.
        try:
            return math.isfinite(actual) and math.isclose(
                actual, expected, rel_tol=0.0, abs_tol=NUMERIC_TOLERANCE
            )
        except OverflowError:
            return False
    return False


def validate_packet_claims(packet: dict[str, Any], claims: object) -> dict[str, Any]:
    """Validate a worker's typed claims against a freshly prepared packet.

    The caller must pass its own trusted packet, never one returned by a worker.
    An empty claim list does not count as successful verification. This
    checks only submitted claims; callers must separately require full
    canonical result coverage before making a publication decision.
    """
    if not isinstance(claims, list) or not claims:
        return {"valid": False, "errors": ["empty_or_invalid_claims"]}
    if len(claims) > 100:
        return {"valid": False, "errors": ["claim_limit_exceeded"]}
    records = {record["evidence_id"]: record for record in packet["evidence"]}
    errors = []
    seen = set()
    for i, claim in enumerate(claims):
        prefix = f"claim_{i}:"
        if not isinstance(claim, dict) or set(claim) != {"evidence_id", "field", "value"}:
            errors.append(prefix + "invalid_shape")
            continue
        evidence_id, field = claim["evidence_id"], claim["field"]
        if not isinstance(evidence_id, str) or not isinstance(field, str) or evidence_id not in records:
            errors.append(prefix + "unknown_evidence")
            continue
        key = (evidence_id, field)
        if key in seen:
            errors.append(prefix + "duplicate_claim")
            continue
        seen.add(key)
        allowed = _allowed_fields(records[evidence_id])
        if field not in allowed:
            errors.append(prefix + "unsupported_field")
        elif not _matches(allowed[field], claim["value"]):
            errors.append(prefix + "value_mismatch")
    return {"valid": not errors, "errors": errors}


def validate_claims(case: Case | dict[str, Any], claims: object) -> dict[str, Any]:
    return validate_packet_claims(evidence_packet(case), claims)


def validate_complete_packet_claims(packet: dict[str, Any], claims: object) -> dict[str, Any]:
    """Require exactly the canonical baseline fields; no more and no fewer."""
    result = validate_packet_claims(packet, claims)
    if not result["valid"]:
        return result
    expected = {(c["evidence_id"], c["field"]) for c in _baseline_from_packet(packet)["claims"]}
    actual = {(c["evidence_id"], c["field"]) for c in claims}
    if expected != actual:
        errors = []
        if expected - actual:
            errors.append("missing_required_fields")
        if actual - expected:
            errors.append("extra_fields")
        return {"valid": False, "errors": errors}
    return result


def _baseline_from_packet(packet: dict[str, Any]) -> dict[str, Any]:
    """Reference result with a small, explicit set of source-bound claims."""
    quality, comparison = packet["evidence"][0], packet["evidence"][-1]
    claims = [
        {"evidence_id": quality["evidence_id"], "field": "valid", "value": quality["valid"]},
        {"evidence_id": comparison["evidence_id"], "field": "status", "value": comparison["status"]},
    ]
    if comparison["status"] == "verified":
        fields = (
            "before.numerator", "before.denominator", "before.rate",
            "after.numerator", "after.denominator", "after.rate",
            "delta_pp", "within_pp", "mix_pp",
            "cohorts.0.delta_pp", "cohorts.1.delta_pp",
        )
        allowed = _allowed_fields(comparison)
        claims.extend({"evidence_id": comparison["evidence_id"], "field": field, "value": allowed[field]} for field in fields)
    return {"status": comparison["status"], "claims": claims, "reason": comparison["reason"]}


def deterministic_baseline(case: Case | dict[str, Any]) -> dict[str, Any]:
    return _baseline_from_packet(evidence_packet(case))
