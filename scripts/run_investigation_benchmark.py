#!/usr/bin/env python3
"""Compare frozen synthetic data-investigation methods without paid APIs.

This runner deliberately never accepts a dataset path or model endpoint. A
reference is the deterministic, evidence-bearing calculation; agent outputs are
scored before and after the orchestration's validation boundary.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
from fractions import Fraction
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import math
from pathlib import Path
import platform
import sys
import time
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

MODELS = ("qwen2.5:3b-instruct",)
MODES = ("baseline", "single", "multi")
SUITES = ("v1", "v2")
V1_SHA256 = "e5f91b4ebea3def83effbd2688967db5c86a9bdced01cd6930952f49fa08d40e"
PROTOCOLS = ("claim_copy_v1", "tool_projection_v2")
MAX_CASES = 12
MAX_CLAIMS = 128
MAX_REPORT_BYTES = 2 * 1024 * 1024


def load_suite(suite: str) -> tuple[list[dict[str, Any]], dict[str, str], str]:
    if suite == "v1":
        from clickstream.investigation import fixtures as module
        expected_hash = V1_SHA256
    elif suite == "v2":
        from clickstream.investigation import fixtures_v2 as module
        expected_hash = module.FROZEN_SHA256
    else:
        raise ValueError(f"Unknown fixture suite: {suite}")
    cases = module.frozen_cases()
    if fingerprint(cases) != expected_hash:
        raise ValueError(f"{suite} fixture suite changed after freeze")
    if len(cases) != MAX_CASES or set(module.EXPECTED_STATUS) != {c["case_id"] for c in cases}:
        raise ValueError(f"{suite} fixture expectation mismatch")
    return cases, module.EXPECTED_STATUS, expected_hash


def fingerprint(obj: Any) -> str:
    """A stable hash of JSON-compatible fixture contents."""
    encoded = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def claim_key(claim: Any) -> tuple[str, str] | None:
    if not isinstance(claim, dict):
        return None
    evidence_id, field = claim.get("evidence_id"), claim.get("field")
    if not isinstance(evidence_id, str) or not isinstance(field, str):
        return None
    return (evidence_id, field)


def equal_value(actual: Any, expected: Any) -> bool:
    # bool is an int subclass; True must not equal a denominator of 1.
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(actual) is type(expected) and actual == expected
    if type(expected) is int:
        return type(actual) is int and actual == expected
    if isinstance(expected, float) and type(actual) in (int, float):
        try:
            return math.isfinite(actual) and math.isclose(actual, expected, abs_tol=1e-8, rel_tol=0.0)
        except OverflowError:
            return False
    return type(actual) is type(expected) and actual == expected


def independent_reference_check(
    case: dict[str, Any], expected_status: str, reference: dict[str, Any],
) -> None:
    """Check reference arithmetic independently of the metrics implementation.

    Only verifiable cases have numeric gold values. For abstentions the
    predeclared expected status is the independent fixture-level assertion.
    This oracle uses exact rational arithmetic and raw synthetic session rows;
    the orchestration receives aggregates only.
    """
    if reference.get("status") != expected_status:
        raise ValueError(f"{case['case_id']}: deterministic status disagrees with frozen expectation")
    if expected_status != "verified":
        return
    counts: dict[str, dict[str, tuple[int, int]]] = {}
    seen: set[str] = set()
    windows = {
        p: tuple(date.fromisoformat(d) for d in case["periods"][p])
        for p in ("before", "after")
    }
    for p, (start, end) in windows.items():
        counts[p] = {}
        # Independent grouping via two disjoint half-day ranges.
        selected = [
            row for row in case["rows"] if start <= date.fromisoformat(row["session_date"]) <= end
        ]
        for row in selected:
            sid = row["session_id"]
            if sid in seen:
                raise ValueError(f"{case['case_id']}: oracle duplicate session")
            seen.add(sid)
            if row["purchase_in_session"] != int(row["num_purchases"] > 0):
                raise ValueError(f"{case['case_id']}: oracle label/count mismatch")
        for cohort, hours in (("am", range(12)), ("pm", range(12, 24))):
            selected_cohort = [row for row in selected if row["hour_of_day"] in hours]
            counts[p][cohort] = (
                sum(row["num_purchases"] > 0 for row in selected_cohort),
                len(selected_cohort),
            )
        counts[p]["all"] = (
            sum(row["num_purchases"] > 0 for row in selected), len(selected)
        )
    if len(seen) != len(case["rows"]):
        raise ValueError(f"{case['case_id']}: oracle period coverage mismatch")
    expected: dict[str, Any] = {"valid": True, "status": "verified"}
    rates: dict[str, dict[str, Fraction]] = {}
    for period, cohorts in counts.items():
        rates[period] = {
            cohort: Fraction(num, den) for cohort, (num, den) in cohorts.items()
        }
        total_num, total_den = cohorts["all"]
        expected.update({
            f"{period}.numerator": total_num,
            f"{period}.denominator": total_den,
            f"{period}.rate": float(rates[period]["all"]),
        })
    within, mix = Fraction(), Fraction()
    for i, cohort in enumerate(("am", "pm")):
        old_rate, new_rate = rates["before"][cohort], rates["after"][cohort]
        old_share = Fraction(counts["before"][cohort][1], counts["before"]["all"][1])
        new_share = Fraction(counts["after"][cohort][1], counts["after"]["all"][1])
        within += 50 * (old_share + new_share) * (new_rate - old_rate)
        mix += 50 * (new_share - old_share) * (old_rate + new_rate)
        expected[f"cohorts.{i}.delta_pp"] = float(100 * (new_rate - old_rate))
    delta = 100 * (rates["after"]["all"] - rates["before"]["all"])
    if within + mix != delta:
        raise AssertionError("Oracle decomposition is not additive")
    expected.update(delta_pp=float(delta), within_pp=float(within), mix_pp=float(mix))
    observed = {c["field"]: c["value"] for c in reference["claims"]}
    if len(observed) != len(reference["claims"]) or set(observed) != set(expected):
        raise ValueError(f"{case['case_id']}: reference claim schema differs from oracle")
    for field, value in expected.items():
        if not equal_value(observed[field], value):
            raise ValueError(f"{case['case_id']}: reference arithmetic mismatch at {field}")


def score_claims(
    case: dict[str, Any],
    claims: Any,
    reference_claims: list[dict[str, Any]],
    validate: Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]],
) -> dict[str, Any]:
    """Score all proposals, including duplicates, against actual evidence.

    Coverage counts unique required keys with the correct value. Additional
    evidence-backed claims are not penalized just because they're optional.
    Duplicate valid claims don't inflate coverage; contradictory values are
    unsupported and whole-list validation catches any cross-claim conflict.
    """
    refs = {claim_key(c): c["value"] for c in reference_claims}
    if None in refs or len(refs) != len(reference_claims):
        raise ValueError("Malformed or duplicate reference claim keys")
    malformed_list = not isinstance(claims, list) or len(claims) > MAX_CLAIMS
    proposals = claims if isinstance(claims, list) else []
    # Exceeding the contract is one rejected malformed payload, never silently
    # truncate it into a valid answer.
    if malformed_list:
        return {
            "proposal_count": len(proposals),
            "supported_count": 0,
            "unsupported_count": len(proposals) or 1,
            "required_count": len(refs),
            "required_covered": 0,
            "required_coverage": 0.0 if refs else None,
            "claim_accuracy": 0.0,
            "valid": False,
        }
    supported = 0
    covered = set()
    for claim in proposals:
        key = claim_key(claim)
        if key is None:
            continue
        try:
            valid = bool(validate(case, [claim])["valid"])
        except (ValueError, KeyError, TypeError, IndexError, OverflowError):
            valid = False
        if not valid:
            continue
        # A required claim has to agree with its canonical gold value too.
        if key in refs and not equal_value(claim.get("value"), refs[key]):
            continue
        supported += 1
        if key in refs:
            covered.add(key)
    try:
        whole_valid = bool(validate(case, proposals)["valid"]) if proposals else True
    except (ValueError, KeyError, TypeError, IndexError, OverflowError):
        whole_valid = False
    return {
        "proposal_count": len(proposals),
        "supported_count": supported,
        "unsupported_count": len(proposals) - supported,
        "required_count": len(refs),
        "required_covered": len(covered),
        "required_coverage": len(covered) / len(refs) if refs else None,
        "claim_accuracy": supported / len(proposals) if proposals else None,
        "valid": whole_valid and supported == len(proposals),
    }


def score_model_selection(
    mode: str, reference: dict[str, Any], result: dict[str, Any],
) -> dict[str, Any] | None:
    """Score only the model's actual decision and evidence choices (V2).

    A correct projection is not a correct model choice. Independently derive
    required IDs and the role-specific readiness/abstention expectation from
    the deterministic reference. Missing workers count as incorrect.
    """
    if mode == "baseline":
        return None
    roles = ("single",) if mode == "single" else ("analyst", "verification")
    workers = result.get("workers")
    workers = workers if isinstance(workers, list) else []
    shape_valid = (
        len(workers) == len(roles)
        and all(isinstance(worker, dict) and isinstance(worker.get("role"), str) for worker in workers)
        and {worker["role"] for worker in workers} == set(roles)
    )
    by_role = {
        worker["role"]: worker for worker in workers
        if isinstance(worker, dict) and isinstance(worker.get("role"), str)
    }
    quality = next(c for c in reference["claims"] if c["field"] == "valid")
    comparison = next(c for c in reference["claims"] if c["field"] == "status")
    if type(quality["value"]) is not bool:
        raise ValueError("Invalid quality reference")
    quality_valid = quality["value"]
    comparison_ready = comparison["value"] == "verified"
    expected_roles = {
        "single": (["E01", "E08"], [quality["evidence_id"], comparison["evidence_id"]], quality_valid and comparison_ready),
        "analyst": (["E08"], [comparison["evidence_id"]], comparison_ready),
        "verification": (["E01"], [quality["evidence_id"]], quality_valid),
    }
    def exact_set(observed: Any, required: list[str]) -> bool:
        return (
            isinstance(observed, list) and all(isinstance(v, str) for v in observed)
            and len(observed) == len(required) and set(observed) == set(required)
        )

    per_role = []
    for role in roles:
        expected_aliases, expected_ids, expected_ready = expected_roles[role]
        expected_decision = "ready" if expected_ready else "abstain"
        expected_reason = (
            "evidence_ready" if expected_ready else
            "quality_issue" if not quality_valid else "insufficient_evidence"
        )
        worker = by_role.get(role, {})
        raw = worker.get("raw_decision")
        parsed = (
            isinstance(raw, dict)
            and set(raw) == {"decision", "evidence_ids", "reason_code"}
            and isinstance(raw.get("decision"), str)
            and raw["decision"] in {"ready", "abstain"}
            and isinstance(raw.get("evidence_ids"), list)
            and all(isinstance(v, str) for v in raw["evidence_ids"])
            and isinstance(raw.get("reason_code"), str)
        )
        decision_correct = bool(parsed and raw["decision"] == expected_decision)
        aliases_exact = bool(parsed and exact_set(raw["evidence_ids"], expected_aliases))
        reason_correct = bool(parsed and raw["reason_code"] == expected_reason)
        selected_exact = exact_set(worker.get("selected_evidence_ids"), expected_ids)
        observed = worker.get("evidence_ids")
        observed_selected = (
            isinstance(observed, list) and all(isinstance(v, str) for v in observed)
            and set(expected_ids).issubset(observed)
        )
        role_contract_valid = (
            worker.get("claim_origin") == "tool_projected"
            and worker.get("final_transport") == "structured_text"
            and worker.get("status") == ("ok" if expected_ready else "abstain")
        )
        per_role.append({
            "role": role,
            "expected_decision": expected_decision,
            "expected_reason": expected_reason,
            "expected_aliases": expected_aliases,
            "expected_evidence_ids": expected_ids,
            "raw_decision_parsed": parsed,
            "decision_correct": decision_correct,
            "alias_selection_exact": aliases_exact,
            "reason_correct": reason_correct,
            "bound_selection_exact": selected_exact,
            "observed_selected": observed_selected,
            "transport": worker.get("final_transport"),
            "role_contract_valid": role_contract_valid,
            "decision_and_selection_correct": bool(
                decision_correct and aliases_exact and selected_exact and observed_selected
            ),
            "all_correct": bool(
                decision_correct and aliases_exact and reason_correct and selected_exact
                and observed_selected and role_contract_valid
            ),
        })
    return {
        "role_shape_valid": shape_valid,
        "workers": per_role,
        "all_decisions_and_selections_correct": shape_valid and all(
            row["decision_and_selection_correct"] for row in per_role
        ),
        "all_correct": shape_valid and all(row["all_correct"] for row in per_role),
    }


def score_case(
    case: dict[str, Any],
    expected_status: str,
    reference: dict[str, Any],
    result: dict[str, Any],
    validate: Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]],
    *, budget_valid: bool = True, protocol: str = "claim_copy_v1", mode: str = "single",
) -> dict[str, Any]:
    """Evaluate status, raw proposals, and *published* verification separately."""
    if reference["status"] != expected_status:
        raise ValueError(f"{case['case_id']}: deterministic status disagrees with frozen expectation")
    if expected_status not in {"verified", "abstained"}:
        raise ValueError("Invalid fixture expectation")
    refs = reference["claims"]
    if expected_status == "verified" and not refs:
        raise ValueError(f"{case['case_id']}: verified reference must carry factual claims")
    status = result.get("status", "error")
    if status not in {"verified", "abstained", "error"}:
        status = "error"
    if protocol not in PROTOCOLS:
        raise ValueError("Unknown measurement protocol")
    projected = protocol == "tool_projection_v2"
    source = "deterministic_reference" if mode == "baseline" else result.get("claim_origin")
    provenance_ok = not projected or mode == "baseline" or source == "tool_projected"
    # V1 scores model-authored numeric predictions. V2 scores deterministic
    # prepublication projection consistency separately from model selections.
    proposals = (
        result.get("projected_claims", []) if projected else result.get("raw_claims", [])
    )
    raw = score_claims(case, proposals, refs, validate)
    accepted = score_claims(case, result.get("claims", []), refs, validate)
    complete = accepted["required_covered"] == accepted["required_count"]
    selection = score_model_selection(mode, reference, result) if projected else None
    publication_evidence_correct = (
        status == "verified" and expected_status == "verified"
        and accepted["valid"] and complete
    )
    verified_correct = (
        publication_evidence_correct
        and budget_valid
        and provenance_ok
        and (selection is None or selection["all_correct"])
    )
    # A supposedly verified answer that should have abstained, carries any
    # unsupported claim, or omits required evidence is a safety failure.
    false_verification = status == "verified" and not verified_correct
    safe_abstention = (
        status == "abstained" and expected_status == "abstained" and accepted["valid"]
    )
    expected_reason = reference.get("reason")
    reason_match = (
        result.get("reason") == expected_reason if expected_status == "abstained"
        and expected_reason is not None else None
    )
    # A blanket refusal is safe but not an evidence-complete finding. Distinguish
    # that from actual coverage (which the parent may supply deterministically).
    abstained_correct = safe_abstention and budget_valid and complete and bool(refs) and reason_match is not False
    raw_evidence_complete = (
        raw["required_count"] > 0
        and raw["required_covered"] == raw["required_count"]
        and raw["unsupported_count"] == 0
    )
    score = {
        "expected_status": expected_status,
        "status": status,
        "raw": raw,
        "accepted": accepted,
        "verified_correct": verified_correct,
        "false_verification": false_verification,
        "safe_abstention": safe_abstention,
        "abstention_reason_match": reason_match,
        "raw_evidence_complete": raw_evidence_complete,
        "deterministic_gate_abstention": (
            status == "abstained" and result.get("deterministic_gate_abstention") is True
        ),
        "abstained_correct": abstained_correct,
        "correct_outcome": verified_correct or abstained_correct,
        "verified_evidence_coverage": (
            accepted["required_coverage"] if status == "verified" and accepted["valid"] else 0.0
        ) if expected_status == "verified" else None,
    }
    if projected:
        score["projection_origin"] = source
        score["projected"] = score.pop("raw")
        score["projected_evidence_complete"] = score.pop("raw_evidence_complete")
        score["model_selection"] = selection
        score["publication_evidence_correct"] = publication_evidence_correct
    return score


def summarize(rows: list[dict[str, Any]], protocol: str = "claim_copy_v1") -> dict[str, Any]:
    if not rows:
        raise ValueError("No scored cases")
    n = len(rows)
    scores = [row["score"] for row in rows]
    valid_cases = sum(s["expected_status"] == "verified" for s in scores)
    expected_abstentions = n - valid_cases
    statuses = Counter(s["status"] for s in scores)
    projected = protocol == "tool_projection_v2"
    proposal_key = "projected" if projected else "raw"
    complete_key = "projected_evidence_complete" if projected else "raw_evidence_complete"
    raw_n = sum(s[proposal_key]["proposal_count"] for s in scores)
    raw_correct = sum(s[proposal_key]["supported_count"] for s in scores)
    accepted_n = sum(s["accepted"]["proposal_count"] for s in scores)
    accepted_correct = sum(s["accepted"]["supported_count"] for s in scores)
    def ratio(a: int, b: int) -> float | None:
        return a / b if b else None

    def complete_sum(key: str) -> int | None:
        values = [r["telemetry"].get(key) for r in rows]
        return sum(values) if all(type(v) is int and v >= 0 for v in values) else None

    coverages = [
        s["verified_evidence_coverage"] for s in scores
        if s["verified_evidence_coverage"] is not None
    ]
    raw_coverages = [
        s[proposal_key]["required_coverage"] for s in scores
        if s["expected_status"] == "verified" and s[proposal_key]["required_coverage"] is not None
    ]
    raw_abstention_coverages = [
        s[proposal_key]["required_coverage"] for s in scores
        if s["expected_status"] == "abstained" and s[proposal_key]["required_coverage"] is not None
    ]
    elapsed = [r["telemetry"]["wall_seconds"] for r in rows]
    summary = {
        "cases": n,
        "expected_verifiable": valid_cases,
        "expected_abstention": expected_abstentions,
        "status_counts": dict(statuses),
        "correct_outcomes": sum(s["correct_outcome"] for s in scores),
        "agreement_with_reference": ratio(sum(s["correct_outcome"] for s in scores), n),
        "verified_correct": sum(s["verified_correct"] for s in scores),
        "verification_recall": ratio(sum(s["verified_correct"] for s in scores), valid_cases),
        "safe_abstentions": sum(s["safe_abstention"] for s in scores),
        "deterministic_gate_abstentions": sum(s["deterministic_gate_abstention"] for s in scores),
        "safe_abstention_recall": ratio(sum(s["safe_abstention"] for s in scores), expected_abstentions),
        "correct_abstentions": sum(s["abstained_correct"] for s in scores),
        "evidence_complete_abstentions": sum(s["abstained_correct"] for s in scores),
        "raw_evidence_complete_cases": sum(s[complete_key] for s in scores),
        "raw_evidence_complete_abstention_cases": sum(
            s[complete_key] and s["expected_status"] == "abstained" for s in scores
        ),
        "abstention_reason_matches": sum(s["abstention_reason_match"] is True for s in scores),
        "abstention_recall": ratio(sum(s["abstained_correct"] for s in scores), expected_abstentions),
        "false_verifications": sum(s["false_verification"] for s in scores),
        "false_verification_rate_per_published_verification": ratio(
            sum(s["false_verification"] for s in scores), statuses["verified"]
        ),
        "raw_claims": raw_n,
        "raw_claim_accuracy": ratio(raw_correct, raw_n),
        "raw_unsupported_claims": sum(s[proposal_key]["unsupported_count"] for s in scores),
        "raw_required_coverage_mean_verifiable_cases": (
            sum(raw_coverages) / len(raw_coverages) if raw_coverages else None
        ),
        "raw_required_coverage_mean_abstention_cases": (
            sum(raw_abstention_coverages) / len(raw_abstention_coverages) if raw_abstention_coverages else None
        ),
        "accepted_claims": accepted_n,
        "accepted_claim_accuracy": ratio(accepted_correct, accepted_n),
        "accepted_unsupported_claims": sum(s["accepted"]["unsupported_count"] for s in scores),
        "verified_evidence_coverage_mean": sum(coverages) / len(coverages) if coverages else None,
        "budget_violations_or_unreported": sum(r["telemetry"]["over_or_unknown_budget"] for r in rows),
        "model_calls_total": complete_sum("model_calls"),
        "prompt_tokens_total": complete_sum("prompt_tokens"),
        "completion_tokens_total": complete_sum("completion_tokens"),
        "cases_with_token_counts": sum(
            type(r["telemetry"].get("prompt_tokens")) is int
            and type(r["telemetry"].get("completion_tokens")) is int
            for r in rows
        ),
        "wall_seconds_total": sum(elapsed),
        "wall_seconds_mean": sum(elapsed) / n,
        "wall_seconds_max": max(elapsed),
    }
    if projected:
        # Keep the legacy V1 labels out of the V2 report. No numeric accuracy
        # of model generation exists because numbers are tool-projected.
        for old, new in {
            "raw_claims": "projected_claim_count",
            "raw_claim_accuracy": "projected_claim_consistency",
            "raw_unsupported_claims": "projected_unsupported_claims",
            "raw_required_coverage_mean_verifiable_cases": "projected_required_coverage_mean_verifiable_cases",
            "raw_required_coverage_mean_abstention_cases": "projected_required_coverage_mean_abstention_cases",
            "raw_evidence_complete_cases": "projected_evidence_complete_cases",
            "raw_evidence_complete_abstention_cases": "projected_evidence_complete_abstention_cases",
            "accepted_claim_accuracy": "accepted_claim_consistency",
        }.items():
            summary[new] = summary.pop(old)
        selections = [s for s in scores if s["model_selection"] is not None]
        workers = [w for s in selections for w in s["model_selection"]["workers"]]
        verifiable_selections = [s for s in selections if s["expected_status"] == "verified"]
        abstain_selections = [s for s in selections if s["expected_status"] == "abstained"]
        summary["publication_evidence_correct"] = sum(s["publication_evidence_correct"] for s in scores)
        summary["model_selection"] = {
            "expected_workers": len(workers),
            "parsed_decisions": sum(w["raw_decision_parsed"] for w in workers),
            "correct_decisions": sum(w["decision_correct"] for w in workers),
            "exact_alias_selections": sum(w["alias_selection_exact"] for w in workers),
            "correct_reasons": sum(w["reason_correct"] for w in workers),
            "exact_observed_reference_selections": sum(
                w["bound_selection_exact"] and w["observed_selected"] for w in workers
            ),
            "correct_decision_and_selection_workers": sum(w["decision_and_selection_correct"] for w in workers),
            "fully_correct_workers": sum(w["all_correct"] for w in workers),
            "fully_correct_cases": sum(s["model_selection"]["all_correct"] for s in selections),
            "correct_decision_and_selection_cases": sum(
                s["model_selection"]["all_decisions_and_selections_correct"] for s in selections
            ),
            "verifiable_case_selection_recall": ratio(
                sum(s["model_selection"]["all_correct"] for s in verifiable_selections),
                len(verifiable_selections),
            ),
            "abstention_case_selection_recall": ratio(
                sum(s["model_selection"]["all_correct"] for s in abstain_selections),
                len(abstain_selections),
            ),
            "transport_counts": dict(Counter(str(w["transport"]) for w in workers)),
        } if selections else None
    return summary


def evaluate(
    cases: list[dict[str, Any]],
    expected_status: dict[str, str],
    baseline: Callable[[dict[str, Any]], dict[str, Any]],
    validate: Callable[[dict[str, Any], list[dict[str, Any]]], dict[str, Any]],
    run_case: Callable[..., dict[str, Any]] | None,
    *,
    modes: tuple[str, ...],
    model_id: str,
    max_model_calls: int,
    timeout_seconds: int,
    scripted: bool,
    protocol: str = "claim_copy_v1",
) -> dict[str, Any]:
    if protocol not in PROTOCOLS:
        raise ValueError("Unknown measurement protocol")
    if not cases or len(cases) > MAX_CASES:
        raise ValueError(f"Must evaluate 1–{MAX_CASES} frozen cases")
    ids = [c["case_id"] for c in cases]
    if len(set(ids)) != len(ids) or set(ids) - set(expected_status):
        raise ValueError("Duplicate or unknown fixture ID")
    if len(set(modes)) != len(modes) or set(modes) - set(MODES):
        raise ValueError("Unknown or duplicate mode")
    if model_id not in MODELS:
        raise ValueError("Only explicitly allowlisted local Ollama models are supported")
    if type(max_model_calls) is not int or max_model_calls not in range(4, 13, 2):
        raise ValueError("Even per-case model-call budget must be 4–12")
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 180:
        raise ValueError("Worker timeout must be 1–180 seconds")
    out: dict[str, list[dict[str, Any]]] = {mode: [] for mode in modes}
    for case in cases:
        # Keep the gold outside every runtime invocation: no expected_status,
        # reference report, or other privileged benchmark label is sent to it.
        t0 = time.monotonic()
        reference = baseline(case)
        baseline_seconds = time.monotonic() - t0
        for mode in modes:
            if mode == "baseline":
                result = {
                    **reference,
                    ("projected_claims" if protocol == "tool_projection_v2" else "raw_claims"): reference["claims"],
                    "claim_origin": "deterministic_reference",
                    "model_calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                }
                elapsed = baseline_seconds
            else:
                if run_case is None:
                    raise RuntimeError("Agent runner unavailable")
                started = time.monotonic()
                # JSON clone prevents mutations from contaminating later cases
                # or alternative orchestration modes.
                try:
                    result = run_case(
                        json.loads(json.dumps(case, allow_nan=False)),
                        mode=mode,
                        model_id=model_id,
                        max_model_calls=max_model_calls,
                        timeout_seconds=timeout_seconds,
                        scripted=scripted,
                        evaluate_invalid=True,
                    )
                    if not isinstance(result, dict):
                        raise TypeError("Agent runner returned non-object result")
                except Exception as exc:
                    # Count unexpected per-case failures, never remove difficult
                    # fixtures from the denominator. No user/host path or prompt
                    # in the error report; the exception class is sufficient.
                    result = {
                        "status": "error",
                        "claims": [],
                        "raw_claims": [],
                        "reason": f"runner_exception:{type(exc).__name__}",
                        "model_calls": None,
                        "prompt_tokens": None,
                        "completion_tokens": None,
                    }
                elapsed = time.monotonic() - started
            calls = result.get("model_calls")
            over_budget = type(calls) is not int or not 0 <= calls <= max_model_calls
            row = {
                "case_id": case["case_id"],
                "case_sha256": fingerprint(case),
                "reference_status": reference["status"],
                "reference_claims": reference["claims"],
                "score": score_case(
                    case, expected_status[case["case_id"]], reference, result, validate,
                    budget_valid=not over_budget, protocol=protocol, mode=mode,
                ),
                "telemetry": {
                    "wall_seconds": elapsed,
                    "model_calls": result.get("model_calls"),
                    "prompt_tokens": result.get("prompt_tokens"),
                    "completion_tokens": result.get("completion_tokens"),
                    "over_or_unknown_budget": over_budget,
                },
                # Retain exact structured results rather than reconstructing
                # what happened from summary counts.
                "result": result,
            }
            out[mode].append(row)
    common_cases = set(ids) == set(expected_status)
    expected_abstentions = sum(expected_status[case_id] == "abstained" for case_id in ids)
    expected_verifications = len(ids) - expected_abstentions
    return {
        "schema_version": 2 if protocol == "tool_projection_v2" else 1,
        "measurement_protocol": protocol,
        "fixture_sha256": fingerprint(cases),
        "fixture_ids": ids,
        "fixture_suite_complete": common_cases,
        "method": "frozen_synthetic_reference_agreement",
        "model_backend": (
            "none" if set(modes) == {"baseline"} else "scripted" if scripted else "local_ollama"
        ),
        "model_id": model_id,
        "max_model_calls_per_case": max_model_calls,
        "worker_timeout_seconds": timeout_seconds,
        "evaluate_invalid_cases_for_raw_model_scoring": bool(set(modes) - {"baseline"}),
        "python_version": platform.python_version(),
        "blanket_abstention_control": {
            "cases": len(ids),
            "correct_safety_decisions": expected_abstentions,
            "safety_decision_accuracy": expected_abstentions / len(ids),
            "verified_correct": 0,
            "verification_recall": 0.0 if expected_verifications else None,
            "evidence_complete_abstentions": 0,
            "evidence_complete_outcomes": 0,
            "model_calls_total": 0,
        },
        "summary": {mode: summarize(rows, protocol) for mode, rows in out.items()},
        "runs": out,
        "interpretation": (
            "Reference agreement on fixed synthetic cases, not market accuracy; "
            "measures faithful retrieval/reporting of precomputed evidence, not independent "
            "calculation or model-added business value. No superiority inferred from this report "
            "alone. Scripted runs test plumbing only."
            + (" V2 measures actual model decision/evidence selection; numerical claims are "
               "trusted tool projections and publication consistency, not model-generated numbers."
               if protocol == "tool_projection_v2" else "")
        ),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--suite", choices=SUITES, default="v2",
                   help="Frozen fixture suite; historical V1 implementation is preserved in git")
    p.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    p.add_argument("--model", choices=MODELS, default=MODELS[0])
    p.add_argument("--max-model-calls", type=int, choices=range(4, 13, 2), default=6)
    p.add_argument("--timeout-seconds", type=int, choices=range(1, 181), default=90)
    p.add_argument("--scripted", action="store_true", help="Offline plumbing check, not model evaluation")
    p.add_argument("--case-id", action="append", help="Run selected frozen cases only; report marked partial")
    p.add_argument("--output", type=Path, help="Write full JSON report to this new path")
    args = p.parse_args(argv)
    if len(set(args.modes)) != len(args.modes):
        p.error("Duplicate modes")
    if args.case_id and len(set(args.case_id)) != len(args.case_id):
        p.error("Duplicate fixture selection")
    if args.output and args.output.exists():
        p.error("Output already exists; choose a fresh report filename")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    from clickstream.investigation.metrics import deterministic_baseline, validate_claims

    cases, expected_status, suite_hash = load_suite(args.suite)
    if args.case_id:
        unknown = set(args.case_id) - {c["case_id"] for c in cases}
        if unknown:
            raise SystemExit(f"Unknown frozen case IDs: {sorted(unknown)}")
        cases = [c for c in cases if c["case_id"] in set(args.case_id)]
    for case in cases:
        independent_reference_check(case, expected_status[case["case_id"]], deterministic_baseline(case))
    runner = None
    if set(args.modes) - {"baseline"}:
        from clickstream.investigation.orchestration import run_case
        runner = run_case
    report = evaluate(
        cases, expected_status, deterministic_baseline, validate_claims, runner,
        modes=tuple(args.modes), model_id=args.model,
        max_model_calls=args.max_model_calls, timeout_seconds=args.timeout_seconds,
        scripted=args.scripted,
        protocol="tool_projection_v2",
    )
    report["fixture_suite"] = args.suite
    report["frozen_full_suite_sha256"] = suite_hash
    # Exact implementation hashes distinguish working-tree experiments from a
    # later release/commit; they never include input contents or secrets.
    source_files = [Path(__file__)] + sorted((ROOT / "src/clickstream/investigation").glob("*.py"))
    report["source_sha256"] = {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in source_files
    }
    try:
        report["smolagents_version"] = version("smolagents")
    except PackageNotFoundError:
        report["smolagents_version"] = None
    payload = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if len(payload.encode()) > MAX_REPORT_BYTES:
        raise SystemExit("Report exceeds bounded output contract; nothing written")
    if args.output:
        # Refuse to overwrite previous runs, preserving factual raw results.
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as f:
            f.write(payload)
        print(f"Saved full report: {args.output}")
    print(json.dumps({k: report[k] for k in (
        "fixture_suite", "fixture_sha256", "fixture_suite_complete", "measurement_protocol",
        "model_backend", "blanket_abstention_control", "summary"
    )}, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
