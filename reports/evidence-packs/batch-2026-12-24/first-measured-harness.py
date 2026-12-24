#!/usr/bin/env python3
"""One-repetition bounded cold CLI vs batch comparison on frozen synthetic events."""
from __future__ import annotations

import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tempfile
from time import perf_counter

REPO = Path("/tmp/metric-evidence-batch-20261224")
GUARD_SHA = "848662fb900cdf75a8c4357fb074db74250b5b8874af262aada439d57d08e1af"
OUT = Path("/tmp/metric-evidence-batch-study-20261224.json")


def encoded(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def env(project):
    allowed = ("PATH", "JAVA_HOME", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL")
    result = {key: os.environ[key] for key in allowed if key in os.environ}
    result.update(PYSPARK_PYTHON=sys.executable, PYSPARK_DRIVER_PYTHON=sys.executable,
                  SPARK_LOCAL_IP="127.0.0.1", PYTHONNOUSERSITE="1",
                  PYTHONPATH=os.pathsep.join((str(project / "src"), str(project / "scripts"))))
    return result


def launch(project, args, timeout=180):
    start = perf_counter()
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as error:
        with subprocess.Popen([sys.executable, *args], cwd=project, env=env(project),
                              stdout=output, stderr=error, start_new_session=True) as child:
            try:
                child.wait(timeout=timeout)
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
        raw, diagnostic = output.read(512 * 1024 + 1), error.read(8192)
        assert child.returncode == 0 and not diagnostic, (args[0], child.returncode)
        assert len(raw) <= 512 * 1024
        return raw, elapsed


def definitions():
    # 3 previously established windows plus 13 distinct approved period pairs.
    # Includes one legitimate empty-after abstention in the full 16 registry.
    w1, w2, w3, w4 = ((4,10), (11,17), (18,24), (25,31))
    pairs = [
        ("week-1-vs-2", w1, w2),
        ("week-2-vs-3", w2, w3),
        ("fortnight-compare", (4,17), (18,31)),
        ("week-3-vs-4", w3, w4),
        ("week-1-vs-3", w1, w3),
        ("week-1-vs-4", w1, w4),
        ("week-2-vs-4", w2, w4),
        ("fortnight-vs-week-3", (4,17), w3),
        ("fortnight-vs-week-4", (4,17), w4),
        ("week-1-vs-fortnight", w1, (18,31)),
        ("week-2-vs-fortnight", w2, (18,31)),
        ("week-1-vs-weeks-2-3", w1, (11,24)),
        ("week-1-vs-weeks-2-4", w1, (11,31)),
        ("weeks-1-3-vs-week-4", (4,24), w4),
        ("weeks-2-3-vs-week-4", (11,24), w4),
    ]
    rows = [{"id": name, "metric": "session_conversion_daypart_v1",
             "source": "local_session_features",
             "periods": {"before": [f"2027-01-{i:02}" for i in before],
                         "after": [f"2027-01-{i:02}" for i in after]}}
            for name, before, after in pairs]
    rows.append({"id": "week-4-vs-empty", "metric": "session_conversion_daypart_v1",
                 "source": "local_session_features",
                 "periods": {"before": ["2027-01-25", "2027-01-31"],
                             "after": ["2027-02-01", "2027-02-07"]}})
    assert len(rows) == 16 and len({encoded(r["periods"]) for r in rows}) == 16
    return rows


def sequential(project, registry, rows, prefix):
    start = perf_counter()
    packs, times = [], []
    for row in rows:
        key = row["id"]
        target = f"{prefix}-{key}.json"
        raw, elapsed = launch(project, ["scripts/investigation_pack.py", "run",
                              "--registry", registry, "--investigation", key, "--export", target])
        assert raw == (project / target).read_bytes()
        pack = json.loads(raw)
        assert pack["definition"]["id"] == key
        packs.append(pack)
        times.append({"id": key, "seconds": elapsed, "bytes": len(raw), "pack_sha256": pack["pack_sha256"]})
    return {"wall_seconds": perf_counter() - start, "pack_calls": times, "packs": packs}


def batch(project, registry, prefix):
    output = f"{prefix}-bundle.json"
    raw, elapsed = launch(project, ["scripts/investigation_batch.py", "run",
                                  "--registry", registry, "--output", output])
    assert raw == (project / output).read_bytes()
    bundle = json.loads(raw)
    verified, verify_seconds = launch(project, ["scripts/investigation_batch.py", "verify", output,
                                                "--expected-sha256", bundle["bundle_sha256"]])
    assert json.loads(verified)["valid"]
    return {"wall_seconds": elapsed, "bundle": bundle, "bundle_bytes": len(raw),
            "offline_verify_seconds": verify_seconds, "offline_verification": json.loads(verified)}


def run(commit):
    started = perf_counter()
    assert OUT.exists() is False
    # Export only committed source/fixture files. No live project data or worktree mutation.
    with tempfile.TemporaryDirectory(prefix="metric-evidence-batch-measure-") as tmp:
        project = Path(tmp)
        archive = subprocess.check_output(["git", "archive", commit, "src", "scripts", "examples",
                                           "requirements.investigation-spark.txt"],
                                          cwd=REPO, timeout=10)
        subprocess.run(["tar", "-xf", "-", "-C", str(project)], input=archive, check=True, timeout=10)
        source = project / "src/clickstream/investigation/local_runtime.py"
        assert sha(source.read_bytes()) == GUARD_SHA
        fixture_output, generation_seconds = launch(project, ["-c",
            "from run_local_registry_demo import normalized_fixture; from pathlib import Path; "
            "Path('fixture.csv').write_bytes(normalized_fixture())"])
        assert not fixture_output
        csv_data = (project / "fixture.csv").read_bytes()
        receipt, import_seconds = launch(project, ["scripts/import_normalized_events.py",
                                              "--input", "fixture.csv", "--complete-sessions"])
        receipt = json.loads(receipt)
        assert receipt["session_count"] == 400 and receipt["event_count"] == 959
        assert receipt["input_sha256"] == sha(csv_data)
        all_rows = definitions()
        comparisons = []
        for count, first_method in ((3, "sequential"), (16, "batch")):
            rows = all_rows[:count]
            registry = f"registry-{count}.json"
            reg = {"registry_version": 1, "investigations": rows}
            (project / registry).write_bytes(encoded(reg))
            prefix = f"run-{count}"
            if first_method == "sequential":
                seq = sequential(project, registry, rows, prefix)
                bat = batch(project, registry, prefix)
            else:
                bat = batch(project, registry, prefix)
                seq = sequential(project, registry, rows, prefix)
            actual = bat["bundle"]["packs"]
            assert len(actual) == count
            for individual, bundled in zip(seq["packs"], actual, strict=True):
                assert encoded(individual) == encoded(bundled)
                assert individual["pack_sha256"] == bundled["pack_sha256"]
            statuses = [p["result"]["status"] for p in actual]
            assert statuses.count("verified") == (3 if count == 3 else 15)
            assert statuses.count("abstained") == (0 if count == 3 else 1)
            comparisons.append({
                "registry_size": count, "method_order": [first_method, "batch" if first_method == "sequential" else "sequential"],
                "registry_sha256": sha(encoded(reg)), "registry": reg,
                "sequential": seq, "batch": bat, "canonical_pack_parity": True,
                "statuses": {s: statuses.count(s) for s in sorted(set(statuses))},
                "elapsed_ratio_sequential_over_batch": seq["wall_seconds"] / bat["wall_seconds"],
            })
        report = {"schema_version": 1, "status": "passed", "committed_source": commit,
                  "source_hashes": {str(p.relative_to(project)): sha(p.read_bytes())
                    for p in [*(project / "src/clickstream/investigation").glob("*.py"),
                              *(project / "scripts").glob("*investigation*.py"),
                              project / "scripts/import_normalized_events.py",
                              project / "scripts/run_local_registry_demo.py",
                              project / "requirements.investigation-spark.txt"]},
                  "harness_sha256": sha(Path(__file__).read_bytes()),
                  "environment": {"system": platform.system(), "architecture": platform.machine(),
                                  "python": platform.python_version(), "spark": version("pyspark")},
                  "fixture": {"input_sha256": sha(csv_data), "bytes": len(csv_data), "receipt": receipt,
                              "generation_seconds": generation_seconds, "import_seconds": import_seconds},
                  "comparisons": comparisons, "elapsed_seconds": perf_counter() - started,
                  "methodology": "One sequential cold-process run per definition including atomic individual export, compared with one batch cold-process run including atomic bundle export; both use fixed local[2] Spark and same imported feature snapshot. Offline verification measured separately. Order alternates across sizes; no cache purge.",
                  "limitations": ["One run per method/size; exploratory timing only, not a latency guarantee.",
                                  "Fixed 400 synthetic complete sessions, no production workload.",
                                  "File-system warmup and OS effects not controlled; startup included.",
                                  "No peak memory, CPU or throughput claim; no model calls or paid services."]}
        with OUT.open("xb") as handle:
            handle.write(encoded(report) + b"\n")
        return report


if __name__ == "__main__":
    report = run(sys.argv[1])
    print(json.dumps({"status": report["status"], "elapsed_seconds": report["elapsed_seconds"],
                      "comparisons": [{k: row[k] for k in ("registry_size", "canonical_pack_parity",
                                       "elapsed_ratio_sequential_over_batch", "statuses")}
                                      for row in report["comparisons"]]}))
