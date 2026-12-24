"""Spawn disposable agent processes; validate every result against source evidence.

This is process-level state isolation, not an operating-system sandbox. The only
model-accessible actions are typed aggregate reads. The parent owns publication.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic
from typing import Any

from .metrics import (deterministic_baseline, evidence_packet, validate_packet_claims,
                      validate_complete_packet_claims, valid_case_id, valid_question)
from .worker import MAX_PACKET_BYTES, MAX_RESULT_BYTES

MODEL_ID = "qwen2.5:3b-instruct"


def _error(case_id: str, role: str, reason: str, elapsed: float) -> dict[str, Any]:
    return {"case_id": case_id, "role": role, "status": "error", "reason_code": reason,
            "claims": [], "evidence_ids": [], "selected_evidence_ids": [], "raw_decision": None,
            "claim_origin": "tool_projected", "final_transport": None, "tool_trace": [],
            "model_calls": None, "prompt_tokens": None,
            "completion_tokens": None, "elapsed_seconds": elapsed, "raw_output": None}


def _worker_env(scratch: str) -> dict[str, str]:
    # Never inherit user credentials, proxy variables, cloud config or PYTHONPATH.
    src = str(Path(__file__).resolve().parents[2])
    return {"PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin", "PYTHONPATH": src,
            "HOME": scratch, "TMPDIR": scratch, "XDG_CACHE_HOME": scratch,
            "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
            "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "TRANSFORMERS_OFFLINE": "1",
            "DO_NOT_TRACK": "1", "NO_PROXY": "127.0.0.1,localhost"}


def _kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _worker_result_valid(result: Any, case_id: str, role: str, budget: int) -> bool:
    keys = {"case_id", "role", "status", "reason_code", "claims", "evidence_ids", "model_calls",
            "prompt_tokens", "completion_tokens", "elapsed_seconds", "raw_output",
            "selected_evidence_ids", "raw_decision", "claim_origin", "final_transport", "tool_trace"}
    if not isinstance(result, dict) or set(result) != keys:
        return False
    if result["case_id"] != case_id or result["role"] != role or result["status"] not in {"ok", "abstain", "error"}:
        return False
    if not isinstance(result["reason_code"], str) or len(result["reason_code"]) > 128:
        return False
    if not isinstance(result["claims"], list) or len(result["claims"]) > 32:
        return False
    if not isinstance(result["evidence_ids"], list) or len(result["evidence_ids"]) > 8 or not all(isinstance(x, str) for x in result["evidence_ids"]):
        return False
    if result["claim_origin"] != "tool_projected" or result["final_transport"] not in {None, "structured_text"}:
        return False
    if not isinstance(result["selected_evidence_ids"], list) or not all(isinstance(x, str) for x in result["selected_evidence_ids"]) or not set(result["selected_evidence_ids"]).issubset(result["evidence_ids"]):
        return False
    if not isinstance(result["tool_trace"], list) or len(result["tool_trace"]) > 2:
        return False
    if result["raw_decision"] is not None and not isinstance(result["raw_decision"], dict):
        return False
    if type(result["model_calls"]) is not int or not 0 <= result["model_calls"] <= budget:
        return False
    for name in ("prompt_tokens", "completion_tokens"):
        if result[name] is not None and (type(result[name]) is not int or result[name] < 0):
            return False
    if type(result["elapsed_seconds"]) not in {int, float} or result["elapsed_seconds"] < 0:
        return False
    return result["raw_output"] is None or isinstance(result["raw_output"], str)


def _run_process(packet: dict[str, Any], role: str, model_id: str, budget: int,
                 timeout_seconds: float, seed: int, scripted: bool) -> dict[str, Any]:
    start = monotonic()
    case_id = packet["case_id"]
    envelope = {"packet": packet, "role": role, "model_id": model_id, "max_model_calls": budget,
                "seed": seed, "scripted": scripted}
    try:
        data = json.dumps(envelope, allow_nan=False, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError):
        return _error(case_id, role, "packet_serialization_error", monotonic() - start)
    if len(data) > MAX_PACKET_BYTES:
        return _error(case_id, role, "packet_limit_exceeded", monotonic() - start)
    with tempfile.TemporaryDirectory(prefix="clickstream-agent-") as scratch:
        try:
            # Worker itself enforces MAX_RESULT_BYTES before writing; stderr is
            # discarded, not an unbounded in-memory pipe. No model-supplied argv.
            process = subprocess.Popen([sys.executable, "-m", "clickstream.investigation.worker"],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       cwd=scratch, env=_worker_env(scratch), start_new_session=True)
        except OSError:
            return _error(case_id, role, "worker_spawn_error", monotonic() - start)
        try:
            stdout, _ = process.communicate(data, timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            _kill_group(process)
            process.communicate()
            return _error(case_id, role, "worker_timeout", monotonic() - start)
        if process.returncode or len(stdout) > MAX_RESULT_BYTES:
            return _error(case_id, role, "worker_exit_or_output_limit", monotonic() - start)
        try:
            result = json.loads(stdout, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
        except (ValueError, TypeError):
            return _error(case_id, role, "worker_protocol_error", monotonic() - start)
        if not _worker_result_valid(result, case_id, role, budget):
            return _error(case_id, role, "worker_contract_error", monotonic() - start)
        return result


def evaluate_workers(packet: dict[str, Any], baseline: dict[str, Any], workers: list[dict[str, Any]]) -> tuple[str, list[Any], str]:
    """Independent deterministic final gate; never accepts a model's 'ok' alone."""
    if baseline["status"] != "verified":
        # Data invalid or sample insufficient: publish only deterministic status
        # evidence, explicitly not a model-derived result or numeric conclusion.
        return "abstained", baseline["claims"], baseline["reason"] or "quality_gate"
    if not workers or any(worker["status"] != "ok" for worker in workers):
        reason = "worker_error" if any(w["status"] == "error" for w in workers) else "worker_abstained"
        return "abstained", [], reason
    aliases = {f"E{i:02d}": record for i, record in enumerate(packet["evidence"], 1)}
    role_kinds = {"single": {"quality", "comparison"}, "analyst": {"comparison"}, "verification": {"quality"}}
    tool_for_kind = {"quality": "read_quality", "comparison": "compare_rates"}
    expected_roles = {"single"} if len(workers) == 1 else {"analyst", "verification"}
    if len(workers) != len(expected_roles) or {worker.get("role") for worker in workers} != expected_roles:
        return "abstained", [], "worker_role_mismatch"
    raw = [claim for worker in workers for claim in worker["claims"]]
    published: list[Any] = []
    claim_map: dict[tuple[str, str], Any] = {}
    for worker in workers:
        if worker["claim_origin"] != "tool_projected" or worker["final_transport"] != "structured_text" or not worker["raw_decision"] or worker["raw_decision"].get("decision") != "ready":
            return "abstained", [], "unsupported_decision"
        selection = worker["raw_decision"]
        ids = selection.get("evidence_ids")
        expected_aliases = {alias for alias, record in aliases.items() if record["kind"] in role_kinds[worker["role"]]}
        if set(selection) != {"decision", "evidence_ids", "reason_code"} or selection.get("reason_code") != "evidence_ready" or not isinstance(ids, list) or not all(isinstance(alias, str) for alias in ids) or len(ids) != len(expected_aliases) or set(ids) != expected_aliases:
            return "abstained", [], "unsupported_decision_selection"
        canonical_ids = {aliases[alias]["evidence_id"] for alias in expected_aliases}
        expected_trace = {(tool_for_kind[aliases[alias]["kind"]], alias) for alias in expected_aliases}
        trace = worker.get("tool_trace")
        if not isinstance(trace, list) or any(not isinstance(item, dict) or set(item) != {"tool", "alias"} or not all(isinstance(v, str) for v in item.values()) for item in trace):
            return "abstained", [], "worker_trace_mismatch"
        if len(trace) != len(expected_trace) or {(item["tool"], item["alias"]) for item in trace} != expected_trace:
            return "abstained", [], "worker_trace_mismatch"
        if set(worker["evidence_ids"]) != canonical_ids or set(worker["selected_evidence_ids"]) != canonical_ids:
            return "abstained", [], "selection_projection_mismatch"
        if set(worker["selected_evidence_ids"]) != {claim["evidence_id"] for claim in worker["claims"] if isinstance(claim, dict) and isinstance(claim.get("evidence_id"), str)}:
            return "abstained", [], "selection_projection_mismatch"
        if not validate_packet_claims(packet, worker["claims"])["valid"]:
            return "abstained", [], "unsupported_worker_claim"
        if any(claim["evidence_id"] not in worker["evidence_ids"] for claim in worker["claims"]):
            return "abstained", [], "unobserved_worker_evidence"
        for claim in worker["claims"]:
            key = claim["evidence_id"], claim["field"]
            if key in claim_map:
                # Identical independently reported evidence may be deduplicated.
                if claim_map[key] != claim["value"]:
                    return "abstained", [], "disagreeing_worker_claims"
            else:
                claim_map[key] = claim["value"]
                published.append(claim)
    required = {(claim["evidence_id"], claim["field"]) for claim in baseline["claims"]}
    if required != set(claim_map) or not raw or not validate_complete_packet_claims(packet, published)["valid"]:
        return "abstained", [], "incomplete_verified_coverage"
    return "verified", published, "all_required_claims_verified"


def _total(workers: list[dict[str, Any]], field: str) -> int | None:
    numbers = [worker[field] for worker in workers]
    return sum(numbers) if all(type(n) is int for n in numbers) else None


def run_case(case: dict[str, Any], mode: str = "single", model_id: str = MODEL_ID,
             max_model_calls: int = 6, timeout_seconds: float = 90, scripted: bool = False,
             seed: int = 17, evaluate_invalid: bool = False) -> dict[str, Any]:
    """Run single- or multi-agent mode with an equal *total* maximum call budget.

    Live execution is local only; scripted mode is for tests, not accuracy data.
    Multi launches two independent processes concurrently; no shared history.
    """
    if mode not in {"single", "multi"}:
        raise ValueError("unsupported mode")
    if type(max_model_calls) is not int or not 4 <= max_model_calls <= 12 or max_model_calls % 2:
        raise ValueError("call budget must be an even integer between 4 and 12")
    if type(timeout_seconds) not in {int, float} or not 0 < timeout_seconds <= 180:
        raise ValueError("worker timeout must be between 0 and 180 seconds")
    if type(scripted) is not bool or type(seed) is not int or type(evaluate_invalid) is not bool:
        raise ValueError("invalid execution settings")
    if model_id != MODEL_ID:
        raise ValueError("only the verified local model is supported")
    started = monotonic()
    packet = evidence_packet(case)
    baseline = deterministic_baseline(case)
    # Invalid metadata is never passed to a worker, even in benchmark mode.
    # Invalid quality is short-circuited unless the caller explicitly exercises
    # the frozen synthetic invalid-data model behavior for evaluation.
    metadata_valid = valid_case_id(case.get("case_id")) and valid_question(case.get("question"))
    deterministic_gate = baseline["status"] != "verified"
    args = (packet, model_id, timeout_seconds, seed, scripted)
    if not metadata_valid or (deterministic_gate and not evaluate_invalid):
        workers = []
    elif mode == "single":
        workers = [_run_process(args[0], "single", args[1], max_model_calls, args[2], args[3], args[4])]
    else:
        budget = max_model_calls // 2
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(_run_process, args[0], role, args[1], budget, args[2], args[3], args[4])
                       for role in ("analyst", "verification")]
            workers = [result.result() for result in results]
    status, claims, reason = evaluate_workers(packet, baseline, workers)
    return {"case_id": packet["case_id"], "mode": mode, "status": status, "claims": claims,
            "raw_claims": [claim for worker in workers for claim in worker["claims"]], "reason": reason,
            "projected_claims": [claim for worker in workers for claim in worker["claims"]],
            "claim_origin": "tool_projected", "selection_protocol": "v2_structured_reference",
            "published_claim_origin": "deterministic_quality_gate" if deterministic_gate else "verified_tool_projection" if status == "verified" else None,
            "workers": workers, "model_calls": _total(workers, "model_calls"),
            "prompt_tokens": _total(workers, "prompt_tokens"), "completion_tokens": _total(workers, "completion_tokens"),
            "elapsed_seconds": monotonic() - started, "execution": "scripted" if scripted else "local_model",
            "max_model_calls": max_model_calls, "deterministic_gate_abstention": deterministic_gate}
