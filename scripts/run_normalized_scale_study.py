#!/usr/bin/env python3
"""Exploratory normalized import and evidence-pack scaling on synthetic sessions."""
from __future__ import annotations

import argparse
import csv
from fractions import Fraction
import hashlib
from importlib.metadata import version
import io
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tempfile
from time import perf_counter
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from clickstream.investigation.registry import canonical_bytes  # noqa: E402
from run_evidence_pack_acceptance import check_oracle, _claims_from_oracle  # noqa: E402
from run_local_registry_demo import prepare_tree, _env  # noqa: E402

VOLUMES = (400, 2000, 10000)
OVER_CAP = 10001
TIMEOUT = 120
MAX_OUTPUT = 64 * 1024
PERIODS = {"before": ["2027-01-04", "2027-01-04"], "after": ["2027-01-11", "2027-01-11"]}
REGISTRY = {
    "registry_version": 1,
    "investigations": [{
        "id": "scale-check", "metric": "session_conversion_daypart_v1",
        "source": "local_session_features", "periods": PERIODS,
    }],
}


class StudyError(RuntimeError):
    """Fixed diagnostic only; no paths, rows, logs or credentials."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise StudyError(code)


def counts(sessions: int) -> dict[str, dict[str, tuple[int, int]]]:
    """Closed-form counts (converted, total). Equal periods; fixed 60→40% AM share."""
    if type(sessions) is not int or sessions not in VOLUMES:
        raise StudyError("invalid_volume")
    return {
        "before": {"am": (3 * sessions // 100, 3 * sessions // 10),
                   "pm": (sessions // 100, sessions // 5)},
        "after": {"am": (sessions // 100, sessions // 5),
                  "pm": (3 * sessions // 200, 3 * sessions // 10)},
    }


def golden(sessions: int) -> dict[str, Any]:
    groups = counts(sessions)

    def summary(n: int, d: int) -> dict:
        return {"numerator": n, "denominator": d, "rate": float(Fraction(n, d))}

    totals = {
        period: tuple(sum(v[i] for v in group.values()) for i in (0, 1))
        for period, group in groups.items()
    }
    # Predeclared exact rational decomposition: within changes only in AM
    # (−5pp × mean AM weight .5 = −2.5pp); traffic mix (AM −1.5pp, PM +1pp).
    return {
        "before": summary(*totals["before"]), "after": summary(*totals["after"]),
        "delta_pp": -3.0, "within_pp": -2.5, "mix_pp": -0.5,
        "cohorts": [
            {"cohort": cohort, "before": summary(*groups["before"][cohort]),
             "after": summary(*groups["after"][cohort]), "delta_pp": delta,
             "within_pp": within, "mix_pp": mix}
            for cohort, delta, within, mix in (
                ("am", -5.0, -2.5, -1.5), ("pm", 0.0, 0.0, 1.0),
            )
        ],
    }


def fixture_bytes(sessions: int) -> bytes:
    """Fixed synthetic complete sessions, two other events and optional purchase."""
    if type(sessions) is not int or sessions not in (*VOLUMES, OVER_CAP):
        raise StudyError("invalid_volume")
    size = VOLUMES[-1] if sessions == OVER_CAP else sessions
    result = io.StringIO(newline="")
    writer = csv.writer(result, lineterminator="\n")
    writer.writerow(("session_id", "event_timestamp_utc", "event_name"))
    groups = counts(size)
    for period, group in groups.items():
        date = PERIODS[period][0]
        for cohort, (converted, total) in group.items():
            hour = "08" if cohort == "am" else "16"
            for index in range(total):
                identity = f"synthetic-scale-{period}-{cohort}-{index:05}"
                # Evenly distribute conversion across sessions rather than placing
                # all converting records together; exactly 'converted' positives.
                purchased = (index * converted) // total != ((index + 1) * converted) // total
                writer.writerow((identity, f"{date}T{hour}:00:00Z", "other"))
                writer.writerow((identity, f"{date}T{hour}:00:15Z", "other"))
                if purchased:
                    writer.writerow((identity, f"{date}T{hour}:00:30Z", "purchase"))
    if sessions == OVER_CAP:
        writer.writerow(("synthetic-scale-over-cap", "2027-01-11T08:01:00Z", "other"))
        writer.writerow(("synthetic-scale-over-cap", "2027-01-11T08:01:15Z", "other"))
    return result.getvalue().encode("utf-8")


def _run(project: Path, args: list[str], *, over_cap: bool = False) -> tuple[dict, float]:
    start = perf_counter()
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as error:
        with subprocess.Popen(
            [sys.executable, *args], cwd=project, env=_env(project),
            stdout=output, stderr=error, start_new_session=True,
        ) as child:
            try:
                child.wait(timeout=TIMEOUT)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
                raise
            elapsed = perf_counter() - start
        output.seek(0)
        error.seek(0)
        raw, diagnostic = output.read(MAX_OUTPUT + 1), error.read(MAX_OUTPUT + 1)
        require(len(raw) <= MAX_OUTPUT and len(diagnostic) <= MAX_OUTPUT, "output_limit")
        if over_cap:
            require(child.returncode == 2 and not raw
                    and diagnostic == b"normalized import: input_refused\n", "expected_cap_refusal_missing")
            return {"status": "refused", "reason": "input_refused"}, elapsed
        require(child.returncode == 0 and not diagnostic, "study_step_failed")
        payload = json.loads(raw)
        require(isinstance(payload, dict), "invalid_output")
        return payload, elapsed


def _write_input(project: Path, sessions: int) -> tuple[bytes, float]:
    started = perf_counter()
    data = fixture_bytes(sessions)
    fd = os.open(project / "synthetic.csv", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    return data, perf_counter() - started


def run_volume(project: Path, sessions: int) -> dict[str, Any]:
    registry = prepare_tree(project, include_ui=False)
    registry.write_bytes(canonical_bytes(REGISTRY))
    data, generation_seconds = _write_input(project, sessions)
    receipt, import_seconds = _run(project, [
        "scripts/import_normalized_events.py", "--input", "synthetic.csv", "--complete-sessions",
    ])
    expected = golden(sessions)
    converted = expected["before"]["numerator"] + expected["after"]["numerator"]
    require(receipt.get("session_count") == sessions
            and receipt.get("converted_sessions") == converted
            and receipt.get("event_count") == sessions * 2 + converted
            and receipt.get("input_sha256") == hashlib.sha256(data).hexdigest(),
            "receipt_oracle_mismatch")
    pack, comparison_seconds = _run(project, [
        "scripts/investigation_pack.py", "run", "--registry", registry.name,
        "--investigation", "scale-check", "--export", "pack.json",
    ])
    check_oracle(pack, _claims_from_oracle(expected))
    require(pack["snapshot"]["row_count"] == sessions, "row_count_mismatch")
    record = {
        "sessions": sessions, "events": receipt["event_count"],
        "converted_sessions": converted, "csv_bytes": len(data),
        "csv_sha256": receipt["input_sha256"], "receipt": receipt,
        "expected": expected, "pack": pack,
        "timings_seconds": {"generate_csv": generation_seconds,
                            "import": import_seconds, "investigate_and_export": comparison_seconds},
        "source_verified": False,
    }
    if sessions == VOLUMES[-1]:
        verified, elapsed = _run(project, [
            "scripts/investigation_pack.py", "verify", "pack.json",
            "--expected-sha256", pack["pack_sha256"], "--check-source", "--registry", registry.name,
        ])
        require(verified["source_verification"]["valid"] is True, "source_verification_failed")
        record["source_verified"] = True
        record["verification"] = verified
        record["timings_seconds"]["source_verification"] = elapsed
    # Count bytes on disk rather than inferring a resource footprint.
    parquet = project / "data/processed/session_features/part-00000.parquet"
    require(parquet.is_file() and not parquet.is_symlink(), "parquet_missing")
    record["parquet_bytes"] = parquet.stat().st_size
    return record


def run_over_cap(project: Path) -> dict:
    prepare_tree(project, include_ui=False)
    data, generation_seconds = _write_input(project, OVER_CAP)
    refusal, elapsed = _run(project, [
        "scripts/import_normalized_events.py", "--input", "synthetic.csv", "--complete-sessions",
    ], over_cap=True)
    require(not (project / "data/processed/session_features").exists(), "unexpected_publication")
    return {
        **refusal, "sessions": OVER_CAP, "events": len(data.splitlines()) - 1,
        "csv_bytes": len(data), "csv_sha256": hashlib.sha256(data).hexdigest(),
        "published": False, "timings_seconds": {"generate_csv": generation_seconds, "import": elapsed},
    }


def _runtime() -> dict:
    # JVM version is measured from the local executable used by Spark. Do not
    # retain its installation path, environment values or arbitrary diagnostics.
    java_home = os.environ.get("JAVA_HOME")
    executable = str(Path(java_home) / "bin/java") if java_home else "java"
    version_probe = subprocess.run(
        [executable, "-version"], env=_env(ROOT), capture_output=True, timeout=5,
    )
    lines = version_probe.stderr.decode("utf-8").splitlines()
    require(version_probe.returncode == 0 and bool(lines), "java_version_unavailable")
    import re
    match = re.fullmatch(r'(?:openjdk|java) version "([0-9A-Za-z.+_-]+)".*', lines[0])
    require(match is not None, "java_version_unavailable")
    return {"python": platform.python_version(), "system": platform.system(),
            "architecture": platform.machine(), "spark": version("pyspark"),
            "py4j": version("py4j"), "java": match.group(1)}


def study() -> dict:
    started = perf_counter()
    runtime = _runtime()
    results = []
    with tempfile.TemporaryDirectory(prefix="metric-evidence-scale-") as directory:
        root = Path(directory)
        for size in VOLUMES:
            project = root / str(size)
            project.mkdir()
            results.append(run_volume(project, size))
        rejected = root / "over-cap"
        rejected.mkdir()
        refusal = run_over_cap(rejected)
    source_files = [
        ROOT / "scripts/run_normalized_scale_study.py",
        ROOT / "scripts/import_normalized_events.py",
        ROOT / "scripts/investigation_pack.py",
        ROOT / "scripts/run_local_registry_demo.py",
        ROOT / "scripts/run_evidence_pack_acceptance.py",
        *sorted((ROOT / "src/clickstream/investigation").glob("*.py")),
    ]
    return {
        "schema_version": 1, "status": "passed", "synthetic": True,
        "environment": runtime,
        "environment_sha256": hashlib.sha256(canonical_bytes(runtime)).hexdigest(),
        "dependency_lock_hashes": {
            name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in ("requirements.investigation-spark.txt", "requirements.investigation-acceptance.txt")
        },
        "source_hashes": {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in source_files},
        "registry_sha256": hashlib.sha256(canonical_bytes(REGISTRY)).hexdigest(),
        "volumes": results, "over_cap": refusal, "elapsed_seconds": perf_counter() - started,
        "limitations": [
            "One cold run per volume; elapsed stages include startup and filesystem effects.",
            "Fixed synthetic complete sessions and bounded event rows; no production workload.",
            "No peak memory, CPU or throughput claim; only measured elapsed time and file sizes.",
            "The 10000-session importer/analysis cap is a contract, not a capacity guarantee.",
            "No model calls, paid API, remote endpoint or user dataset.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", type=Path, help="New report file, no overwrite")
    args = parser.parse_args()
    try:
        report = canonical_bytes(study()) + b"\n"
        require(len(report) <= 1024 * 1024, "report_limit")
        if args.output is None:
            sys.stdout.buffer.write(report)
        else:
            fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(report)
        return 0
    except StudyError as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception:
        print('{"status":"failed","error":"scale_study_failed"}', file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
