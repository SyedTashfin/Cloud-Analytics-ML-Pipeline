#!/usr/bin/env python3
"""Export the committed, immutable V2 benchmark to a static public replay.

Every source hash, fixture hash and case hash must still match. No inference,
raw worker content, external network call, or synthesized measurement occurs.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TRACKED_REPORT = ROOT / "reports" / "investigation" / "v2" / "live-qwen2.5-3b.json"
OUTPUT = ROOT / "web" / "public" / "replay.json"
REPORT_SHA256 = "968e30b72b39b9839b5c1714fa5391d884a0c9a93594d1982d16d6d551d630d9"
SOURCE_PATHS = {
    "scripts/run_investigation_benchmark.py",
    *[
        f"src/clickstream/investigation/{name}.py"
        for name in (
            "__init__",
            "agents",
            "fixtures",
            "fixtures_v2",
            "metrics",
            "orchestration",
            "spark_input",
            "worker",
        )
    ],
}
MAX_REPORT_BYTES = 2 * 1024 * 1024
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from clickstream.investigation.fixtures_v2 import (  # noqa: E402
    EXPECTED_STATUS,
    FROZEN_SHA256,
    frozen_cases,
)
from clickstream.investigation.metrics import deterministic_baseline  # noqa: E402
from scripts.run_investigation_benchmark import summarize  # noqa: E402
from scripts.serve_investigation import (  # noqa: E402
    MODES,
    build_public_report,
    scenarios,
    strict_json,
)


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _fixture_hash(value: Any) -> str:
    return _sha(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    )


def build_replay(raw: bytes) -> dict[str, Any]:
    report_sha = _sha(raw)
    if report_sha != REPORT_SHA256 or len(raw) > MAX_REPORT_BYTES:
        raise ValueError("committed report hash mismatch")
    report = strict_json(raw)
    cases = frozen_cases()
    ids = list(EXPECTED_STATUS)
    if (
        report["schema_version"] != 2
        or report["measurement_protocol"] != "tool_projection_v2"
        or report["fixture_suite"] != "v2"
        or report["model_backend"] != "local_ollama"
        or report["model_id"] != "qwen2.5:3b-instruct"
        or report["fixture_suite_complete"] is not True
        or report["evaluate_invalid_cases_for_raw_model_scoring"] is not True
        or report["max_model_calls_per_case"] != 6
        or report["worker_timeout_seconds"] != 45
        or report["fixture_ids"] != ids
        or _fixture_hash(cases) != FROZEN_SHA256
        or report["fixture_sha256"] != FROZEN_SHA256
        or report["frozen_full_suite_sha256"] != FROZEN_SHA256
    ):
        raise ValueError("benchmark or fixture identity mismatch")
    hashes = report["source_sha256"]
    if set(hashes) != SOURCE_PATHS or any(
        _sha((ROOT / path).read_bytes()) != hashes[path] for path in SOURCE_PATHS
    ):
        raise ValueError("benchmark source hash mismatch")
    if set(report["runs"]) != set(MODES) or set(report["summary"]) != set(MODES):
        raise ValueError("benchmark mode mismatch")
    runs: dict[str, Any] = {}
    for mode in MODES:
        entries = report["runs"][mode]
        if [entry["case_id"] for entry in entries] != ids:
            raise ValueError("benchmark case order or coverage mismatch")
        if summarize(entries, protocol="tool_projection_v2") != report["summary"][mode]:
            raise ValueError("benchmark summary mismatch")
        runs[mode] = {}
        for case, entry in zip(cases, entries, strict=True):
            cid = case["case_id"]
            expected = deterministic_baseline(case)
            if (
                entry["case_sha256"] != _fixture_hash(case)
                or entry["reference_status"] != EXPECTED_STATUS[cid]
                or entry["reference_status"] != expected["status"]
                or entry["reference_claims"] != expected["claims"]
            ):
                raise ValueError("benchmark case hash or reference mismatch")
            payload = build_public_report(
                case,
                mode,
                entry["result"],
                execution="recorded_replay",
                telemetry=entry["telemetry"],
            )
            if payload["status"] != entry["score"]["status"]:
                raise ValueError("benchmark result status mismatch")
            runs[mode][cid] = payload
    return {
        "schema_version": 1,
        "execution": "recorded_replay",
        "fixture_suite": "v2",
        "fixture_sha256": FROZEN_SHA256,
        "report_sha256": report_sha,
        "source_sha256": hashes,
        "model_id": report["model_id"],
        "smolagents_version": report["smolagents_version"],
        "measurement_protocol": report["measurement_protocol"],
        "evaluate_invalid_cases_for_raw_model_scoring": True,
        "max_model_calls_per_case": report["max_model_calls_per_case"],
        "worker_timeout_seconds": report["worker_timeout_seconds"],
        "scenarios": scenarios(),
        "summary": report["summary"],
        "blanket_abstention_control": report["blanket_abstention_control"],
        "interpretation": report["interpretation"],
        "runs": runs,
    }


def export_bytes() -> bytes:
    # The tracked path is fixed in source, not a CLI argument or uploaded path.
    raw = TRACKED_REPORT.read_bytes()
    return (
        json.dumps(build_replay(raw), indent=2, sort_keys=True, allow_nan=False) + "\n"
    ).encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv:
        print(
            "No arguments accepted; export uses the immutable tracked report.",
            file=sys.stderr,
        )
        return 2
    try:
        payload = export_bytes()
        if (
            OUTPUT.is_symlink()
            or OUTPUT.parent.is_symlink()
            or OUTPUT.parent.parent.is_symlink()
        ):
            raise ValueError("unsafe web output")
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        if OUTPUT.exists() and OUTPUT.read_bytes() == payload:
            print("Replay already matches the verified report.")
        else:
            OUTPUT.write_bytes(payload)
            print("Exported verified replay to web/public/replay.json.")
    except (OSError, ValueError, KeyError, TypeError):
        print(
            "Replay refused: tracked report, fixture or source verification failed.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
