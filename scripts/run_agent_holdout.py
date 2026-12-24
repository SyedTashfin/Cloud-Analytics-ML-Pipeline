#!/usr/bin/env python3
"""Preregistered local agent decision holdout; explicit freeze and live gates."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import http.client
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
from time import monotonic
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from clickstream.investigation import fixtures_holdout as fixture  # noqa: E402
from clickstream.investigation.fixtures_v2 import frozen_cases as v2_cases  # noqa: E402
from clickstream.investigation.metrics import (  # noqa: E402
    deterministic_baseline, read_quality, validate_claims,
)
from run_investigation_benchmark import (  # noqa: E402
    independent_reference_check, score_case, summarize,
)

MANIFEST = ROOT / "docs/agent-holdout-manifest.json"
MODEL = "qwen2.5:3b-instruct"
MODEL_SEED = 17
BUDGET = 6
WORKER_TIMEOUT = 90
WALL_BUDGET = 45 * 60
MAX_REPORT_BYTES = 8 * 1024 * 1024
PROTOCOL = "tool_projection_v2"
INFRA_REASONS = {
    "worker_spawn_error", "worker_timeout", "worker_exit_or_output_limit",
    "worker_protocol_error", "worker_contract_error", "worker_execution_failed",
    "worker_input_or_runtime_error", "packet_serialization_error", "packet_limit_exceeded",
}


class HoldoutError(RuntimeError):
    """Fixed diagnostic only."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise HoldoutError(code)


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def frozen_input() -> tuple[list[dict], dict]:
    manifest = json.loads(MANIFEST.read_bytes())
    require(canonical(manifest) == canonical(fixture.manifest()), "manifest_changed")
    cases = fixture.frozen_cases()
    require(len(cases) == 32, "case_count_mismatch")
    projections = [fixture.projection_sha256(c) for c in cases]
    require(len(set(projections)) == 32
            and not set(projections).intersection(fixture.projection_sha256(c) for c in v2_cases()),
            "duplicate_projection")
    expected = {entry["case_id"]: entry for entry in manifest["cases"]}
    # Full fixture verification before any real or scripted agent call.
    for case in cases:
        check_reference(case, expected[case["case_id"]])
    return cases, expected


def check_reference(case: dict, expected: dict) -> dict:
    reference = deterministic_baseline(case)
    require(reference["status"] == expected["status"]
            and reference["reason"] == expected["reason"], "gold_status_reason_mismatch")
    quality = read_quality(case)
    issues = {} if expected["quality_issue"] is None else {expected["quality_issue"]: 1}
    require(quality["issues"] == issues, "gold_quality_issue_mismatch")
    independent_reference_check(case, expected["status"], reference)
    if expected["gold"] is not None:
        gold = expected["gold"]
        claims = {c["field"]: c["value"] for c in reference["claims"]}
        for period in ("before", "after"):
            n, d = gold[period]
            require(claims[f"{period}.numerator"] == n and claims[f"{period}.denominator"] == d
                    and abs(claims[f"{period}.rate"] - float(Fraction(n, d))) < 1e-8,
                    "gold_count_mismatch")
        independent = {k: gold[k] for k in ("delta_pp", "within_pp", "mix_pp")}
        independent.update({f"cohorts.{i}.delta_pp": change
                            for i, change in enumerate(gold["cohort_delta_pp"])})
        for key, rational in independent.items():
            require(abs(claims[key] - float(Fraction(rational))) < 1e-8, "gold_decomposition_mismatch")
    return reference


def sources() -> dict[str, str]:
    # Preserve the earlier frozen sources byte-for-byte, and fingerprint every
    # actual decision implementation plus new runner and preregistration.
    names = [Path(__file__), ROOT / "scripts/run_investigation_benchmark.py",
             ROOT / "requirements.investigation.txt", MANIFEST,
             ROOT / "docs/agent-holdout-protocol.md",
             *sorted((ROOT / "src/clickstream/investigation").glob("*.py"))]
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in names}


def local_digest() -> str:
    """Read only fixed loopback model inventory; never dispatch model generation."""
    connection = http.client.HTTPConnection("127.0.0.1", 11434, timeout=5)
    try:
        connection.request("GET", "/api/tags")
        response = connection.getresponse()
        raw = response.read(1024 * 1024 + 1)
        require(response.status == 200 and len(raw) <= 1024 * 1024, "model_inventory_unavailable")
        models = json.loads(raw)["models"]
        matches = [m["digest"] for m in models if m.get("name") == MODEL]
        require(len(matches) == 1 and isinstance(matches[0], str)
                and re.fullmatch(r"[a-f0-9]{64}", matches[0]) is not None, "model_digest_unavailable")
        return matches[0]
    finally:
        connection.close()


def freeze_record(model_digest: str | None) -> dict:
    return {
        "schema_version": 1, "model_id": MODEL, "model_digest": model_digest,
        "fixture_sha256": fixture.manifest()["fixture_sha256"],
        "source_sha256": sources(),
        "environment": {"python": platform.python_version(), "system": platform.system(),
                        "architecture": platform.machine(), "smolagents": version("smolagents"),
                        "openai": version("openai")},
        "protocol": PROTOCOL, "model_seed": MODEL_SEED, "call_budget": BUDGET,
        "worker_timeout": WORKER_TIMEOUT, "wall_budget": WALL_BUDGET,
        "mode_order": "single,multi for odd cases; multi,single for even cases",
        "max_consecutive_infra_failures": 3,
    }


def _write_new(path: Path, payload: dict) -> None:
    raw = canonical(payload) + b"\n"
    require(len(raw) <= MAX_REPORT_BYTES, "report_limit")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(raw)
        file.flush()
        os.fsync(file.fileno())


class Checkpoint:
    """Single fresh run; atomic replacements only of the originally owned report."""

    def __init__(self, path: Path, report: dict):
        self.path = path
        _write_new(path, report)
        self.identity = self._identity()

    def _identity(self) -> tuple[int, int]:
        info = self.path.lstat()
        return info.st_dev, info.st_ino

    def write(self, report: dict) -> None:
        require(self._identity() == self.identity, "checkpoint_changed")
        raw = canonical(report) + b"\n"
        require(len(raw) <= MAX_REPORT_BYTES, "report_limit")
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(prefix=".agent-holdout-", dir=self.path.parent,
                                             delete=False) as handle:
                temp_path = Path(handle.name)
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            require(self._identity() == self.identity, "checkpoint_changed")
            os.replace(temp_path, self.path)
            self.identity = self._identity()
            # On systems supporting directory fsync, persist rename metadata.
            fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            except OSError:
                pass
            finally:
                os.close(fd)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


def resource_stop() -> str | None:
    """Conservative macOS gate. No resource metric is used as a model result."""
    if platform.system() != "Darwin":
        return "resource_checks_unavailable"
    try:
        power = subprocess.run(["/usr/bin/pmset", "-g", "batt"], capture_output=True,
                               timeout=5, check=True).stdout.decode()
        if "Battery Power" in power:
            match = re.search(r"\b(\d{1,3})%", power)
            if match is None or int(match.group(1)) < 35:
                return "battery_pressure"
        elif "AC Power" not in power:
            return "power_state_unknown"
        memory = subprocess.run(["/usr/bin/memory_pressure", "-Q"], capture_output=True,
                                timeout=5, check=True).stdout.decode()
        match = re.search(r"System-wide memory free percentage:\s*(\d+)%", memory)
        if match is None:
            return "memory_state_unknown"
        if int(match.group(1)) < 10:
            return "memory_pressure"
        if os.getloadavg()[0] > max(2, (os.cpu_count() or 1) * 2):
            return "cpu_pressure"
    except (OSError, ValueError, subprocess.SubprocessError):
        return "resource_checks_unavailable"
    return None


def order(index: int) -> tuple[str, str]:
    return ("single", "multi") if index % 2 == 0 else ("multi", "single")


def measure(case: dict, expected: dict, mode: str, runner: Callable[..., dict], *, scripted: bool) -> dict:
    reference = check_reference(case, expected)
    start = monotonic()
    try:
        result = runner(json.loads(canonical(case)), mode=mode, model_id=MODEL,
                        max_model_calls=BUDGET, timeout_seconds=WORKER_TIMEOUT,
                        scripted=scripted, seed=MODEL_SEED, evaluate_invalid=True)
        require(isinstance(result, dict), "runner_result_invalid")
    except Exception:
        result = {"status": "error", "claims": [], "projected_claims": [], "workers": [],
                  "reason": "runner_exception", "model_calls": None, "prompt_tokens": None,
                  "completion_tokens": None}
    elapsed = monotonic() - start
    calls = result.get("model_calls")
    unknown = type(calls) is not int or not 0 <= calls <= BUDGET
    score = score_case(case, expected["status"], reference, result, validate_claims,
                       budget_valid=not unknown, protocol=PROTOCOL, mode=mode)
    workers = result.get("workers", [])
    infra = result.get("status") == "error" or any(
        w.get("status") == "error" and w.get("reason_code") in INFRA_REASONS for w in workers
    )
    return {
        "case_id": case["case_id"], "mode": mode, "category": expected["category"],
        "case_sha256": fixture.fingerprint(case), "reference_status": reference["status"],
        "reference_claims": reference["claims"], "score": score,
        "telemetry": {"wall_seconds": elapsed, "model_calls": calls,
                      "prompt_tokens": result.get("prompt_tokens"),
                      "completion_tokens": result.get("completion_tokens"),
                      "over_or_unknown_budget": unknown, "infrastructure_failure": infra},
        "result": result,
    }


def execute(output: Path, frozen: dict, *, scripted: bool,
            runner: Callable[..., dict], guard: Callable[[], str | None] = resource_stop) -> dict:
    cases, expected = frozen_input()
    report = {
        "schema_version": 1, "freeze": frozen, "execution": "scripted" if scripted else "local_model",
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "status": "in_progress", "stop_reason": None, "pending_attempt": None,
        "expected_cases": 32, "expected_runs": 64, "runs": [],
        "blanket_abstention_control": {"safe_status_decisions": 12, "total": 32, "valid_recall": 0.0},
        "interpretation": "Measures faithful decision/evidence selection on synthetic precomputed metrics; "
                          "not independent model arithmetic, business adoption, production accuracy or superiority.",
    }
    checkpoint = Checkpoint(output, report)
    start = monotonic()
    consecutive = 0
    stop = None
    try:
        for index, case in enumerate(cases):
            for mode in order(index):
                if not scripted:
                    stop = guard()
                    if stop is None and monotonic() - start + WORKER_TIMEOUT + 5 > WALL_BUDGET:
                        stop = "wall_budget"
                    if stop is None and local_digest() != frozen["model_digest"]:
                        stop = "model_digest_changed"
                    if stop:
                        break
                report["pending_attempt"] = {"case_id": case["case_id"], "mode": mode}
                checkpoint.write(report)
                row = measure(case, expected[case["case_id"]], mode, runner, scripted=scripted)
                report["runs"].append(row)
                report["pending_attempt"] = None
                # A verification published on invalid data or unsupported
                # claims is a stop, regardless of scripted/live setting.
                if row["score"]["false_verification"]:
                    stop = "false_verification"
                elif row["telemetry"]["infrastructure_failure"]:
                    consecutive += 1
                    if consecutive >= 3:
                        stop = "consecutive_infrastructure_failures"
                else:
                    consecutive = 0
                checkpoint.write(report)
                if stop:
                    break
            if stop:
                break
    except KeyboardInterrupt:
        stop = "operator_interrupt"
    except Exception:
        stop = "run_failure"
    report["stop_reason"] = stop
    report["status"] = "complete" if stop is None and len(report["runs"]) == 64 else "partial"
    if not scripted and stop is None:
        try:
            if local_digest() != frozen["model_digest"]:
                report["status"], report["stop_reason"] = "partial", "model_digest_changed"
            if sources() != frozen["source_sha256"]:
                report["status"], report["stop_reason"] = "partial", "source_changed"
        except Exception:
            report["status"], report["stop_reason"] = "partial", "final_provenance_unavailable"
    report["elapsed_seconds"] = monotonic() - start
    report["summary"] = {
        mode: summarize(rows, PROTOCOL) if rows else None
        for mode in ("single", "multi")
        for rows in [[row for row in report["runs"] if row["mode"] == mode]]
    }
    report["completed_runs"] = len(report["runs"])
    report["missing_runs"] = report["expected_runs"] - report["completed_runs"]
    checkpoint.write(report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--freeze-only", action="store_true", help="Record fixed local model digest; no generation")
    modes.add_argument("--scripted", action="store_true", help="Offline plumbing, not model evaluation")
    modes.add_argument("--live", action="store_true", help="Explicit bounded local run")
    parser.add_argument("--output", type=Path, required=True, help="New freeze or report file")
    parser.add_argument("--freeze-file", type=Path, help="Required for live execution")
    args = parser.parse_args()
    try:
        frozen_input()
        if args.freeze_only:
            require(args.freeze_file is None, "invalid_arguments")
            _write_new(args.output, freeze_record(local_digest()))
            print('{"status":"frozen","model_generation":false}')
            return 0
        if args.scripted:
            require(args.freeze_file is None, "invalid_arguments")
            frozen = freeze_record(None)
        else:
            require(args.freeze_file is not None, "freeze_required")
            require(args.freeze_file.is_file() and args.freeze_file.stat().st_size <= 1024 * 1024,
                    "freeze_invalid")
            supplied = json.loads(args.freeze_file.read_bytes())
            frozen = freeze_record(local_digest())
            require(supplied == frozen, "freeze_mismatch")
        from clickstream.investigation.orchestration import run_case
        report = execute(args.output, frozen, scripted=args.scripted, runner=run_case)
        print(json.dumps({k: report[k] for k in ("status", "completed_runs", "missing_runs", "stop_reason")}))
        return 0 if report["status"] == "complete" else 1
    except Exception:
        print('{"status":"failed","error":"holdout_refused"}', file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
