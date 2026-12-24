#!/usr/bin/env python3
"""Run a bounded conversion investigation and print only verified JSON evidence.

Synthetic data and deterministic calculation are the defaults. Local Parquet
and real local-agent execution require explicit flags. No model prompt, dataset
path, credentials, or remote endpoint can be supplied on the command line.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from clickstream.investigation.fixtures import frozen_cases  # noqa: E402
from clickstream.investigation.metrics import (  # noqa: E402
    Case,
    deterministic_baseline,
    evidence_packet,
    validate_complete_packet_claims,
)
from clickstream.investigation.spark_input import (  # noqa: E402
    SparkInputError,
    load_session_features_case,
)

_CASE_IDS = tuple(f"case-{i:02}" for i in range(1, 13))
_REASONS = {
    None,
    "invalid_data",
    "insufficient_sessions",
    "all_required_claims_verified",
    "quality_gate",
    "worker_error",
    "worker_abstained",
    "unsupported_worker_claim",
    "unobserved_worker_evidence",
    "disagreeing_worker_claims",
    "incomplete_verified_coverage",
}
_SPARK_ERRORS = {
    "project_root_invalid",
    "session_features_missing_or_unsafe",
    "session_features_symlink",
    "session_features_file_limit",
    "session_features_special_file",
    "invalid_periods",
    "invalid_case_id",
    "invalid_question",
    "invalid_row_limit",
    "local_spark_required",
    "session_features_schema_invalid",
    "row_limit_exceeded",
    "no_selected_sessions",
    "snapshot_changed",
    "session_features_read_failed",
    "session_features_cleanup_failed",
    "invalid_session_id",
    "duplicate_session",
    "invalid_session_date",
    "invalid_hour",
    "invalid_purchase_label",
    "invalid_purchase_count",
    "purchase_label_mismatch",
}


class CliError(ValueError):
    """Fixed, operator-readable code; never interpolate an argument value."""


class _Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> None:
        # argparse's default errors echo invalid values supplied by the caller.
        raise CliError("invalid_arguments")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--case-id", choices=_CASE_IDS, help="frozen synthetic case (default case-02)"
    )
    source.add_argument(
        "--local-features",
        action="store_true",
        help="read the fixed local session_features export",
    )
    parser.add_argument("--before-start", help="inclusive date, YYYY-MM-DD")
    parser.add_argument("--before-end", help="inclusive date, YYYY-MM-DD")
    parser.add_argument("--after-start", help="inclusive date, YYYY-MM-DD")
    parser.add_argument("--after-end", help="inclusive date, YYYY-MM-DD")
    parser.add_argument(
        "--mode",
        choices=("baseline", "single", "multi"),
        default="baseline",
        help="baseline is deterministic; single/multi call the fixed local Ollama model",
    )
    return parser


def _periods(args: argparse.Namespace) -> dict[str, list[str]] | None:
    values = (args.before_start, args.before_end, args.after_start, args.after_end)
    if not args.local_features:
        if any(value is not None for value in values):
            raise CliError("date_windows_require_local_features")
        return None
    if not all(values):
        raise CliError("local_features_requires_four_dates")
    try:
        parsed = [date.fromisoformat(value) for value in values]
    except (TypeError, ValueError):
        raise CliError("invalid_periods") from None
    if (
        tuple(day.isoformat() for day in parsed) != values
        or not parsed[0] <= parsed[1] < parsed[2] <= parsed[3]
    ):
        raise CliError("invalid_periods")
    return {"before": list(values[:2]), "after": list(values[2:])}


def _load_local(periods: dict[str, list[str]]) -> Case:
    # Optional Spark installation is not needed for the default synthetic path.
    from clickstream.investigation.local_runtime import (
        LocalRuntimeError, require_fresh_local_runtime, require_owned_local_session,
    )

    try:
        require_fresh_local_runtime()
    except LocalRuntimeError as exc:
        raise CliError(str(exc)) from None
    try:
        from pyspark.sql import SparkSession
    except ImportError:
        raise CliError("pyspark_not_installed") from None
    with tempfile.TemporaryDirectory(prefix="clickstream-local-spark-") as scratch:
        spark = None
        try:
            spark = (
                SparkSession.builder.master("local[2]")
                .appName("clickstream-conversion-investigation")
                .config("spark.ui.enabled", "false")
                .config("spark.ui.showConsoleProgress", "false")
                .config("spark.driver.host", "127.0.0.1")
                .config("spark.driver.bindAddress", "127.0.0.1")
                .config("spark.sql.session.timeZone", "UTC")
                .config("spark.sql.shuffle.partitions", "2")
                .config("spark.default.parallelism", "2")
                .config("spark.sql.warehouse.dir", str(Path(scratch) / "warehouse"))
                .config("spark.hadoop.fs.defaultFS", "file:///")
                .getOrCreate()
            )
            try:
                require_owned_local_session(spark)
            except LocalRuntimeError as exc:
                raise CliError(str(exc)) from None
            spark.sparkContext.setLogLevel("ERROR")
            return load_session_features_case(
                spark,
                project_root=ROOT,
                case_id="local-session-features",
                periods=periods,
            )
        finally:
            if spark is not None:
                spark.stop()


def _run_local_agent(case: Case, mode: str) -> dict[str, Any]:
    # Import the optional agent runtime only after an operator opts in.
    from clickstream.investigation.orchestration import run_case

    return run_case(case, mode=mode, evaluate_invalid=False)


def _source_evidence(packet: dict[str, Any], status: str) -> list[dict[str, Any]]:
    # The canonical packet is computed in the parent, not by an agent. When
    # publication abstains, do not expose partial numeric comparisons as facts.
    quality, comparison = packet["evidence"][0], packet["evidence"][-1]
    if status == "verified":
        return [quality, comparison]
    return [
        quality,
        {key: comparison[key] for key in ("evidence_id", "kind", "status", "reason")},
    ]


def _payload(case: Case, mode: str, source: str) -> tuple[dict[str, Any], bool]:
    packet = evidence_packet(case)
    baseline = deterministic_baseline(case)
    result = baseline if mode == "baseline" else _run_local_agent(case, mode)
    status, claims, reason = (
        result.get("status"),
        result.get("claims"),
        result.get("reason"),
    )
    if status not in {"verified", "abstained"} or not isinstance(claims, list):
        raise CliError("publication_contract_error")
    if reason is not None and (not isinstance(reason, str) or reason not in _REASONS):
        raise CliError("publication_contract_error")
    if status == "verified":
        if (
            baseline["status"] != "verified"
            or not validate_complete_packet_claims(packet, claims)["valid"]
        ):
            raise CliError("publication_contract_error")
    elif claims:
        if (
            baseline["status"] != "abstained"
            or not validate_complete_packet_claims(packet, claims)["valid"]
        ):
            raise CliError("publication_contract_error")

    runtime_error = reason == "worker_error"
    if mode != "baseline":
        workers = result.get("workers")
        if not isinstance(workers, list) or not all(
            isinstance(worker, dict) for worker in workers
        ):
            raise CliError("publication_contract_error")
        runtime_error = runtime_error or any(
            worker.get("status") == "error" for worker in workers
        )
        if status == "verified" and (
            runtime_error
            or not workers
            or any(w.get("status") != "ok" for w in workers)
        ):
            raise CliError("publication_contract_error")

    # Explicit selection, never serialize result['workers'], raw_claims,
    # raw_output or any model-authored prose from internal evaluation traces.
    return (
        {
            "case_id": packet["case_id"],
            "source": source,
            "mode": mode,
            "question": packet["question"],
            "periods": case["periods"],
            "status": status,
            "reason": reason,
            "claims": claims,
            "evidence": _source_evidence(packet, status),
        },
        runtime_error,
    )


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        periods = _periods(args)
        if periods is None:
            case_id = args.case_id or "case-02"
            case = next(case for case in frozen_cases() if case["case_id"] == case_id)
            source = "synthetic"
        else:
            case = _load_local(periods)
            source = "local_session_features"
        payload, runtime_error = _payload(case, args.mode, source)
        # Encode entirely before printing, preventing a partial result on error.
        print(json.dumps(payload, indent=2, allow_nan=False, sort_keys=True))
        if runtime_error:
            print("investigation: worker_error", file=sys.stderr)
            return 1
        return 0
    except CliError as exc:
        print(f"investigation: {exc}", file=sys.stderr)
        return 2
    except SparkInputError as exc:
        code = str(exc)
        print(
            f"investigation: {code if code in _SPARK_ERRORS else 'local_input_error'}",
            file=sys.stderr,
        )
        return 2
    except Exception:
        # An exception may contain a private path, row, endpoint, or model data.
        print("investigation: runtime_error", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
