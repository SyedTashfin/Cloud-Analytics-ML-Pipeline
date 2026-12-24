"""One-way, size-limited subprocess transport for a single tool-only agent."""

from __future__ import annotations

import contextlib
import json
import sys
from time import monotonic
from typing import Any

from .metrics import valid_case_id, valid_question

MAX_PACKET_BYTES = 131_072
MAX_RESULT_BYTES = 65_536


def _valid_packet(packet: Any) -> bool:
    if not isinstance(packet, dict) or set(packet) != {"case_id", "question", "evidence"}:
        return False
    if not valid_case_id(packet["case_id"]):
        return False
    if not valid_question(packet["question"]):
        return False
    records = packet["evidence"]
    if not isinstance(records, list) or not 1 <= len(records) <= 8:
        return False
    # The parent generated these records; still enforce boundary shape and no raw
    # row fields. Fixed aggregate record schemas and a recursively bounded size.
    allowed = {
        "quality": {"evidence_id", "kind", "valid", "issues", "row_count", "in_window_count", "cohort_counts"},
        "summary": {"evidence_id", "kind", "period", "cohort", "numerator", "denominator", "rate", "status", "reason", "window"},
        "comparison": {"evidence_id", "kind", "status", "before", "after", "delta_pp", "cohorts", "within_pp", "mix_pp", "reason"},
    }
    ids: set[str] = set()
    for record in records:
        if not isinstance(record, dict) or record.get("kind") not in allowed:
            return False
        if set(record) != allowed[record["kind"]]:
            return False
        evidence_id = record.get("evidence_id")
        if not isinstance(evidence_id, str) or len(evidence_id) > 128 or evidence_id in ids:
            return False
        ids.add(evidence_id)
        if record["kind"] == "quality":
            if type(record["valid"]) is not bool or not isinstance(record["issues"], dict):
                return False
            if not all(isinstance(k, str) and type(v) is int for k, v in record["issues"].items()):
                return False
            counts = record["cohort_counts"]
            if not isinstance(counts, dict) or set(counts) != {"before", "after"}:
                return False
            if not all(isinstance(c, dict) and set(c) == {"am", "pm"} and all(type(n) is int for n in c.values()) for c in counts.values()):
                return False
        elif record["kind"] == "summary":
            if not _valid_summary(record, allowed["summary"]):
                return False
        else:
            if not all(_valid_summary(record[p], allowed["summary"]) for p in ("before", "after")):
                return False
            cohorts = record["cohorts"]
            if not isinstance(cohorts, list) or len(cohorts) not in {0, 2}:
                return False
            for cohort in cohorts:
                if not isinstance(cohort, dict) or set(cohort) != {"cohort", "before", "after", "delta_pp", "within_pp", "mix_pp"}:
                    return False
                if not all(_valid_summary(cohort[p], allowed["summary"]) for p in ("before", "after")):
                    return False
                if not all(type(cohort[k]) in {int, float} for k in ("delta_pp", "within_pp", "mix_pp")):
                    return False
    return True


def _valid_summary(summary: Any, keys: set[str]) -> bool:
    if not isinstance(summary, dict) or set(summary) != keys or summary["kind"] != "summary":
        return False
    for name in ("period", "cohort", "status", "evidence_id"):
        if not isinstance(summary[name], str) or len(summary[name]) > 128:
            return False
    for name in ("numerator", "denominator"):
        if summary[name] is not None and type(summary[name]) is not int:
            return False
    if summary["rate"] is not None and type(summary["rate"]) not in {int, float}:
        return False
    window = summary["window"]
    if window is not None and (not isinstance(window, list) or len(window) != 2 or not all(isinstance(d, str) and len(d) == 10 for d in window)):
        return False
    return summary["reason"] is None or isinstance(summary["reason"], str) and len(summary["reason"]) <= 128


def _main() -> int:
    start = monotonic()
    case_id, role = "unknown", "unknown"
    try:
        data = sys.stdin.buffer.read(MAX_PACKET_BYTES + 1)
        if len(data) > MAX_PACKET_BYTES:
            raise ValueError("packet byte limit")
        envelope = json.loads(data)
        if not isinstance(envelope, dict) or set(envelope) != {"packet", "role", "model_id", "max_model_calls", "seed", "scripted"}:
            raise ValueError("worker envelope")
        packet = envelope["packet"]
        if not _valid_packet(packet):
            raise ValueError("aggregate packet")
        case_id, role = packet["case_id"], envelope["role"]
        model_id, budget = envelope["model_id"], envelope["max_model_calls"]
        scripted, seed = envelope["scripted"], envelope["seed"]
        if type(scripted) is not bool or type(seed) is not int or type(budget) is not int:
            raise ValueError("worker settings")
        # Logs cannot be conflated with transport data or leak into reports.
        with open("/dev/null", "w", encoding="utf-8") as quiet, contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            from .agents import ScriptedModel, execute_worker, local_model, ROLES
            if role not in ROLES or not 2 <= budget <= 12:
                raise ValueError("worker role or budget")
            model = ScriptedModel(role) if scripted else local_model(model_id, seed)
            result = execute_worker(packet, role, model, budget)
    except Exception:
        # Do not echo arbitrary exception messages/prompts/credentials into reports.
        result = {"case_id": case_id, "role": role, "status": "error", "reason_code": "worker_input_or_runtime_error",
                  "claims": [], "evidence_ids": [], "selected_evidence_ids": [], "raw_decision": None,
                  "claim_origin": "tool_projected", "final_transport": None, "tool_trace": [],
                  "model_calls": 0, "prompt_tokens": None,
                  "completion_tokens": None, "elapsed_seconds": monotonic() - start, "raw_output": None}
    try:
        encoded = json.dumps(result, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (ValueError, TypeError):
        return 2
    if len(encoded) > MAX_RESULT_BYTES:
        return 3
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
