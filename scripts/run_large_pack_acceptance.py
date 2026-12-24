#!/usr/bin/env python3
"""Reproduce a private synthetic 25k schema-v2 CLI pack and acceptance receipt."""
from __future__ import annotations

import argparse
import hashlib
from importlib.metadata import version
import platform
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from clickstream.investigation.local_runtime import require_fresh_local_runtime, require_owned_local_session  # noqa: E402
from clickstream.investigation.registry import canonical_bytes  # noqa: E402
from investigation_pack import _quiet_cli  # noqa: E402
from run_spark_aggregation_diversity_study import (  # noqa: E402
    PERIODS, SEED, compare_tree, fixture, independent_oracle, schema,
)

N = 25_000
DEFINITION = {"id": "diverse-25k", "metric": "session_conversion_daypart_v1",
              "source": "local_session_features", "periods": PERIODS}
PINNED_SCRIPTS = ("investigation_pack.py", "investigation_large.py", "run_investigation_large_worker.py")


class AcceptanceError(RuntimeError):
    """Fixed diagnostic only."""


def require(condition, reason):
    if not condition:
        raise AcceptanceError(reason)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=10)


def copy_source(project):
    """Copy only committed code, not working-tree data or private configuration."""
    commit = _git("rev-parse", "HEAD").decode("ascii").strip()
    names = _git("ls-tree", "-r", "--name-only", commit, "src/clickstream/investigation").decode().splitlines()
    require(len(names) < 64 and all(n.startswith("src/clickstream/investigation/") and n.endswith(".py")
                                    and ".." not in Path(n).parts for n in names), "source_tree_refused")
    names.extend(["src/clickstream/__init__.py", *(f"scripts/{n}" for n in PINNED_SCRIPTS)])
    hashes = {}
    for name in names:
        data = _git("show", f"{commit}:{name}")
        require(len(data) <= 256 * 1024, "source_size_refused")
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        hashes[name] = _sha(data)
    for name in ("scripts/run_large_pack_acceptance.py", "scripts/run_spark_aggregation_diversity_study.py",
                 "scripts/run_spark_aggregation_study.py", "requirements.investigation-spark.txt"):
        data = _git("show", f"{commit}:{name}")
        require(data == (ROOT / name).read_bytes(), "source_changed")
        hashes[name] = _sha(data)
    return commit, hashes


def generate(project):
    # This script owns the generator session. Pin Python workers before Spark
    # startup; do not assume the system Python matches the driver.
    os.environ["PYSPARK_PYTHON"] = sys.executable
    os.environ["PYSPARK_DRIVER_PYTHON"] = sys.executable
    os.environ.setdefault("SPARK_LOCAL_IP", "127.0.0.1")
    require_fresh_local_runtime()
    from pyspark.sql import SparkSession
    started = perf_counter()
    rows = fixture(N)
    gold = independent_oracle(rows)
    changed = list(rows)
    index = next(i for i, row in enumerate(changed) if row[3] == 0)
    sid, day, hour, _, _ = changed[index]
    changed[index] = (sid, day, hour, 1, 1)
    mutated = independent_oracle(changed)
    spark = (SparkSession.builder.master("local[2]").appName("synthetic-large-pack-acceptance")
             .config("spark.ui.enabled", "false").config("spark.ui.showConsoleProgress", "false")
             .config("spark.driver.host", "127.0.0.1").config("spark.driver.bindAddress", "127.0.0.1")
             .config("spark.sql.session.timeZone", "UTC").config("spark.sql.shuffle.partitions", "2")
             .config("spark.default.parallelism", "2").config("spark.hadoop.fs.defaultFS", "file:///")
             .config("spark.sql.warehouse.dir", str(project / "warehouse")).getOrCreate())
    try:
        require_owned_local_session(spark)
        spark.sparkContext.setLogLevel("ERROR")
        for destination, values in ((project / "data/processed/session_features", rows),
                                    (project / "mutated_features", changed)):
            spark.createDataFrame(values, schema()).repartition(2).write.mode("error").parquet(str(destination))
    finally:
        spark.stop()
    return gold, mutated, perf_counter() - started


def cli(project, args, expected_error=None):
    command = [sys.executable, "scripts/investigation_large.py", *args]
    allowed = ("PATH", "JAVA_HOME", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env.update(PYSPARK_PYTHON=sys.executable, PYSPARK_DRIVER_PYTHON=sys.executable,
               SPARK_LOCAL_IP="127.0.0.1", PYTHONNOUSERSITE="1")
    started = perf_counter()
    result = subprocess.run(command, cwd=project, env=env, capture_output=True, timeout=195)
    elapsed = perf_counter() - started
    require(len(result.stdout) <= 65536 and len(result.stderr) <= 65536, "cli_output_limit")
    if expected_error is not None:
        require(result.returncode == 2 and not result.stdout
                and json.loads(result.stderr) == {"error": expected_error}, "expected_source_refusal_missing")
        return {"error": expected_error}, elapsed
    require(result.returncode == 0 and not result.stderr, "cli_failed")
    return json.loads(result.stdout), elapsed


def match(pack, expected):
    require(pack["schema_version"] == 2 and pack["snapshot"]["row_count"] == N,
            "pack_schema_mismatch")
    snapshot = pack["snapshot"]
    require(snapshot["group_count"] == expected["group_count"]
            and snapshot["selected_input_sha256"] == expected["v1_projection_encoding_sha256"]
            and snapshot["grouped_projection_v2_sha256"] == expected["grouped_projection_v2_sha256"],
            "projection_mismatch")
    compare_tree(expected["comparison"], pack["result"]["evidence"][1])


def run(output):
    require(not output.exists() and not output.is_symlink(), "output_exists")
    # The receipt binds not just lock bytes but the actual installed runtime.
    lock = (ROOT / "requirements.investigation-spark.txt").read_text(encoding="utf-8")
    pinned = {line.split("==", 1)[0]: line.split("==", 1)[1].split()[0]
              for line in lock.splitlines() if line.startswith(("pyspark==", "py4j=="))}
    require(set(pinned) == {"pyspark", "py4j"}
            and all(version(name) == expected for name, expected in pinned.items()), "runtime_lock_mismatch")
    runtime = {"python": platform.python_version(), "system": platform.system(),
               "architecture": platform.machine(), "spark": version("pyspark"), "py4j": version("py4j")}
    with tempfile.TemporaryDirectory(prefix="large-pack-acceptance-") as directory:
        project = Path(directory)
        commit, hashes = copy_source(project)
        registry = {"registry_version": 1, "investigations": [DEFINITION]}
        (project / "registry.json").write_bytes(canonical_bytes(registry))
        with _quiet_cli():
            gold, mutated, generation_seconds = generate(project)
        pack, run_seconds = cli(project, ["run", "--registry", "registry.json", "--investigation",
                                          "diverse-25k", "--output", "pack.json"])
        match(pack, gold)
        raw = (project / "pack.json").read_bytes()
        require(raw == canonical_bytes(pack) + b"\n", "export_mismatch")
        digest = pack["pack_sha256"]
        args = ["verify", "pack.json", "--expected-sha256", digest]
        offline, offline_seconds = cli(project, args)
        source, source_seconds = cli(project, [*args, "--check-source", "--registry", "registry.json"])
        require(offline == {"valid": True, "verification": "offline", "pack_sha256": digest}
                and source == {"valid": True, "verification": "source", "pack_sha256": digest},
                "verification_failed")
        # Replace only the explicitly disposable synthetic source with the
        # separately staged one-row mutation (never overwrite a real dataset).
        target = project / "data/processed/session_features"
        target.rename(project / "original_features")
        (project / "mutated_features").rename(target)
        refusal, refusal_seconds = cli(project, [*args, "--check-source", "--registry", "registry.json"],
                                       expected_error="source_mismatch")
        still_offline, second_offline_seconds = cli(project, args)
        require(still_offline == offline, "offline_after_mutation_failed")
        changed, changed_seconds = cli(project, ["run", "--registry", "registry.json", "--investigation",
                                                 "diverse-25k"])
        match(changed, mutated)
        require(changed["pack_sha256"] != digest, "mutation_not_detected")
        receipt = {
            "schema_version": 1, "status": "passed", "synthetic": True,
            "source_commit": commit, "source_sha256": hashes, "environment": runtime,
            "reproduction": "python scripts/run_large_pack_acceptance.py --output-dir NEW_DIRECTORY",
            "seed": SEED, "sessions": N, "registry": registry,
            "pack_sha256": digest, "artifact_sha256": _sha(raw), "artifact_bytes": len(raw),
            "independent_oracle": gold, "offline_verification": offline, "source_verification": source,
            "mutation": {"selected_rows_changed": 1, "old_offline_valid": still_offline["valid"],
                         "old_source_verification": refusal, "changed_pack_sha256": changed["pack_sha256"],
                         "changed_selected_input_sha256": changed["snapshot"]["selected_input_sha256"],
                         "changed_independent_oracle": mutated},
            "timings_seconds": {"generate_both_snapshots": generation_seconds, "run": run_seconds,
                                "offline": offline_seconds, "source": source_seconds, "mutation_refusal": refusal_seconds,
                                "offline_after_mutation": second_offline_seconds, "changed_run": changed_seconds},
            "limitation": "Synthetic fixed 25k complete-session fixture; no adoption, production capacity, or timing guarantee.",
        }
        # Publish only verified aggregate artifacts, never generated CSV/Parquet.
        output.mkdir(mode=0o700, exist_ok=False)
        for name, data in (("large-pack-v2.json", raw), ("acceptance-receipt.json", canonical_bytes(receipt) + b"\n")):
            fd = os.open(output / name, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as file:
                file.write(data)
        return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output-dir", required=True, type=Path, help="New private directory, two aggregate artifacts only")
    args = parser.parse_args()
    try:
        receipt = run(args.output_dir)
        print(json.dumps({"status": receipt["status"], "sessions": receipt["sessions"],
                          "pack_sha256": receipt["pack_sha256"]}))
        return 0
    except Exception:
        print('{"status":"failed","error":"large_acceptance_refused"}', file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
