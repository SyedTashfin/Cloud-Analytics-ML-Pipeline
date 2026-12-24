#!/usr/bin/env python3
"""One-repetition bounded cold CLI vs batch comparison on frozen synthetic events."""
from __future__ import annotations

import argparse
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
from time import perf_counter

REPO = Path(__file__).resolve().parents[1]
ARCHIVE_PATHS = ("src", "scripts", "examples", "requirements.investigation-spark.txt")
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_FILES = 1024
MAX_REPORT_BYTES = 2 * 1024 * 1024


class StudyError(RuntimeError):
    """Fixed diagnostic only; no private paths or subprocess output."""


def require(condition, reason):
    if not condition:
        raise StudyError(reason)


def resolve_commit(requested):
    # Only a literal hex object ID or default HEAD, not arbitrary git revision
    # expressions, refs/options, remotes or URLs.
    if requested is not None:
        require(re.fullmatch(r"[a-fA-F0-9]{7,64}", requested) is not None,
                "invalid_source_commit")
    result = subprocess.run(
        ["git", "rev-parse", "--verify", (requested or "HEAD") + "^{commit}"],
        cwd=REPO, capture_output=True, check=True, timeout=10,
    )
    commit = result.stdout.decode("ascii").strip()
    require(re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", commit) is not None,
            "invalid_source_commit")
    return commit


def extract_code(commit, project):
    # Git archive includes only tracked, committed inputs. Reject symbolic
    # links, devices, traversal and excessive archive sizes before copying.
    with tempfile.TemporaryFile() as output:
        subprocess.run(["git", "archive", commit, *ARCHIVE_PATHS], cwd=REPO,
                       stdout=output, stderr=subprocess.DEVNULL, check=True, timeout=20)
        require(os.fstat(output.fileno()).st_size <= MAX_ARCHIVE_BYTES, "archive_size_limit")
        output.seek(0)
        files = 0
        total = 0
        with tarfile.open(fileobj=output, mode="r:") as archive:
            for member in archive:
                files += 1
                require(files <= MAX_ARCHIVE_FILES, "archive_file_limit")
                path = Path(member.name)
                require(not path.is_absolute() and ".." not in path.parts
                        and bool(path.parts) and path.parts[0] in ARCHIVE_PATHS,
                        "archive_path_refused")
                require(member.isdir() or member.isfile(), "archive_type_refused")
                if member.isdir():
                    (project / path).mkdir(parents=True, exist_ok=True)
                    continue
                require(member.size >= 0, "archive_size_limit")
                total += member.size
                require(total <= MAX_ARCHIVE_BYTES, "archive_size_limit")
                # Only tracked code, shell helpers, JSON examples and lockfile.
                require(path.suffix in {".py", ".sh", ".json", ".txt"}, "archive_suffix_refused")
                destination = project / path
                destination.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                require(source is not None, "archive_read_failed")
                with source:
                    raw = source.read(member.size + 1)
                require(len(raw) == member.size, "archive_read_failed")
                with destination.open("xb") as handle:
                    handle.write(raw)


def publish_report(output, report):
    raw = encoded(report) + b"\n"
    require(len(raw) <= MAX_REPORT_BYTES, "report_limit")
    # Anchor the destination directory and publish a private staged inode
    # atomically only if the requested name remains absent.
    dfd = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    temp_name = ".registry-batch-study-" + os.urandom(16).hex()
    created = False
    try:
        require(output.name not in ("", ".", ".."), "invalid_output")
        fd = os.open(temp_name, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600, dir_fd=dfd)
        created = True
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temp_name, output.name, src_dir_fd=dfd, dst_dir_fd=dfd, follow_symlinks=False)
    finally:
        if created:
            os.unlink(temp_name, dir_fd=dfd)
        os.close(dfd)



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
        require(child.returncode == 0 and not diagnostic, "subprocess_failed")
        require(len(raw) <= 512 * 1024, "subprocess_output_limit")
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
    require(len(rows) == 16 and len({encoded(r["periods"]) for r in rows}) == 16,
            "registry_duplicate_periods")
    return rows


def sequential(project, registry, rows, prefix):
    start = perf_counter()
    packs, times = [], []
    for row in rows:
        key = row["id"]
        target = f"{prefix}-{key}.json"
        raw, elapsed = launch(project, ["scripts/investigation_pack.py", "run",
                              "--registry", registry, "--investigation", key, "--export", target])
        require(raw == (project / target).read_bytes(), "export_mismatch")
        pack = json.loads(raw)
        require(pack["definition"]["id"] == key, "definition_mismatch")
        packs.append(pack)
        times.append({"id": key, "seconds": elapsed, "bytes": len(raw), "pack_sha256": pack["pack_sha256"]})
    return {"wall_seconds": perf_counter() - start, "pack_calls": times, "packs": packs}


def batch(project, registry, prefix):
    output = f"{prefix}-bundle.json"
    raw, elapsed = launch(project, ["scripts/investigation_batch.py", "run",
                                  "--registry", registry, "--output", output])
    require(raw == (project / output).read_bytes(), "export_mismatch")
    bundle = json.loads(raw)
    verified, verify_seconds = launch(project, ["scripts/investigation_batch.py", "verify", output,
                                                "--expected-sha256", bundle["bundle_sha256"]])
    require(json.loads(verified)["valid"] is True, "bundle_verification_failed")
    return {"wall_seconds": elapsed, "bundle": bundle, "bundle_bytes": len(raw),
            "offline_verify_seconds": verify_seconds, "offline_verification": json.loads(verified)}


def run(commit, output, reverse):
    started = perf_counter()
    require(not output.exists() and not output.is_symlink(), "output_exists")
    # Export only committed source/fixture files. No live project data or worktree mutation.
    with tempfile.TemporaryDirectory(prefix="metric-evidence-batch-measure-") as tmp:
        project = Path(tmp)
        extract_code(commit, project)
        source = project / "src/clickstream/investigation/local_runtime.py"
        require(source.is_file(), "local_runtime_guard_required")
        fixture_output, generation_seconds = launch(project, ["-c",
            "from run_local_registry_demo import normalized_fixture; from pathlib import Path; "
            "Path('fixture.csv').write_bytes(normalized_fixture())"])
        require(not fixture_output, "fixture_generation_output")
        csv_data = (project / "fixture.csv").read_bytes()
        receipt, import_seconds = launch(project, ["scripts/import_normalized_events.py",
                                              "--input", "fixture.csv", "--complete-sessions"])
        receipt = json.loads(receipt)
        require(receipt["session_count"] == 400 and receipt["event_count"] == 959
                and receipt["input_sha256"] == sha(csv_data), "fixture_receipt_mismatch")
        all_rows = definitions()
        comparisons = []
        plan = ((3, "batch"), (16, "sequential")) if reverse else ((3, "sequential"), (16, "batch"))
        for count, first_method in plan:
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
            require(len(actual) == count, "bundle_count_mismatch")
            for individual, bundled in zip(seq["packs"], actual, strict=True):
                require(encoded(individual) == encoded(bundled)
                        and individual["pack_sha256"] == bundled["pack_sha256"], "pack_parity_failed")
            statuses = [p["result"]["status"] for p in actual]
            require(statuses.count("verified") == (3 if count == 3 else 15)
                    and statuses.count("abstained") == (0 if count == 3 else 1), "unexpected_status")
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
                                  "python": platform.python_version(), "spark": version("pyspark"),
                                  "py4j": version("py4j")},
                  "local_runtime_guard_sha256": sha(source.read_bytes()),
                  "order": "reversed" if reverse else "original",
                  "fixture": {"input_sha256": sha(csv_data), "bytes": len(csv_data), "receipt": receipt,
                              "generation_seconds": generation_seconds, "import_seconds": import_seconds},
                  "comparisons": comparisons, "elapsed_seconds": perf_counter() - started,
                  "methodology": "One sequential cold-process run per definition including atomic individual export, compared with one batch cold-process run including atomic bundle export; both use fixed local[2] Spark and same imported feature snapshot. Offline verification measured separately. Order alternates across sizes; no cache purge.",
                  "limitations": ["One run per method/size; exploratory timing only, not a latency guarantee.",
                                  "Fixed 400 synthetic complete sessions, no production workload.",
                                  "File-system warmup and OS effects not controlled; startup included.",
                                  "No peak memory, CPU or throughput claim; no model calls or paid services."]}
        publish_report(output, report)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source-commit", help="Trusted local commit object ID; default current HEAD")
    parser.add_argument("--output", required=True, type=Path, help="New private report, no overwrite")
    parser.add_argument("--order", choices=("original", "reverse"), default="reverse")
    args = parser.parse_args()
    try:
        commit = resolve_commit(args.source_commit)
        report = run(commit, args.output, args.order == "reverse")
        print(json.dumps({"status": report["status"], "elapsed_seconds": report["elapsed_seconds"],
                          "comparisons": [{k: row[k] for k in ("registry_size", "canonical_pack_parity",
                                           "elapsed_ratio_sequential_over_batch", "statuses")}
                                          for row in report["comparisons"]]}))
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception:
        print('{"status":"failed","error":"batch_study_refused"}', file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
