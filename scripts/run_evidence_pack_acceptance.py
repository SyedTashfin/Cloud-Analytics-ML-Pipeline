#!/usr/bin/env python3
"""Exercise real registry transports against a newly generated synthetic event dataset.

No input paths, datasets, model calls, remote endpoints, or paid APIs are accepted.
Only a fresh disposable project is created; the report contains aggregate packs only.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
import hashlib
import http.client
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import platform
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
from time import perf_counter
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from clickstream.investigation.packs import verify_pack  # noqa: E402
from clickstream.investigation.registry import canonical_bytes, load_registry  # noqa: E402

STEP_TIMEOUT = 120
MAX_OUTPUT = 64 * 1024
REPORT_LIMIT = 1024 * 1024


class AcceptanceError(RuntimeError):
    """Fixed acceptance check failed; no data paths or child diagnostics."""


def assert_check(condition: bool, code: str) -> None:
    if not condition:
        raise AcceptanceError(code)


def environment(project: Path) -> dict[str, str]:
    # Enough environment for local Python and Java; no cloud/model credentials.
    inherited = ("PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "JAVA_HOME", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in inherited if key in os.environ}
    env.update(PYSPARK_PYTHON=sys.executable, PYSPARK_DRIVER_PYTHON=sys.executable,
               SPARK_LOCAL_IP="127.0.0.1", PYTHONPATH=str(project / "src"))
    return env


def run_command(
    project: Path, args: list[str], *, expected_failure: bool = False,
) -> tuple[bytes, float]:
    start = perf_counter()
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as error:
        with subprocess.Popen(
            [sys.executable, *args], cwd=project, env=environment(project),
            stdout=output, stderr=error, start_new_session=True,
        ) as process:
            try:
                process.wait(timeout=STEP_TIMEOUT)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
                raise AcceptanceError("subprocess_timeout") from None
        elapsed = perf_counter() - start
        output.seek(0)
        data = output.read(MAX_OUTPUT + 1)
        assert_check(len(data) <= MAX_OUTPUT, "subprocess_output_limit")
        assert_check((process.returncode != 0) == expected_failure, "unexpected_exit")
        if expected_failure:
            assert_check(not data, "failure_emitted_artifact")
            error.seek(0)
            raw_error = error.read(MAX_OUTPUT + 1)
            assert_check(raw_error == b'{"error":"verification_refused"}\n',
                         "source_failure_reason_unexpected")
        return data, elapsed


def _json(raw: bytes) -> dict:
    assert_check(len(raw) <= MAX_OUTPUT, "transport_output_limit")
    try:
        value = json.loads(raw)
        assert_check(isinstance(value, dict), "invalid_transport_json")
        return value
    except (ValueError, UnicodeError):
        raise AcceptanceError("invalid_transport_json") from None


def cli(project: Path, *args: str, expected_failure: bool = False) -> tuple[dict, float]:
    raw, elapsed = run_command(
        project, ["scripts/investigation_pack.py", *args], expected_failure=expected_failure,
    )
    return ({}, elapsed) if expected_failure else (_json(raw), elapsed)


async def mcp_packs(project: Path, registry: Path, ids: list[str]) -> tuple[dict, float]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    parameters = StdioServerParameters(
        command=sys.executable,
        args=[str(project / "scripts/serve_investigation_mcp.py"), "--registry", str(registry)],
        env=environment(project),
        cwd=project,
    )
    start = perf_counter()
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await asyncio.wait_for(session.initialize(), timeout=20)
            tools = (await asyncio.wait_for(session.list_tools(), timeout=20)).tools
            names = {tool.name: tool for tool in tools}
            assert_check(set(names) == {"list_investigations", "compare_conversion"},
                         "mcp_tool_contract")
            assert_check(names["compare_conversion"].annotations.readOnlyHint is True,
                         "mcp_not_read_only")
            listed = await asyncio.wait_for(session.call_tool("list_investigations", {}), timeout=20)
            assert_check(not listed.isError and sorted(
                item["id"] for item in listed.structuredContent["investigations"]
            ) == sorted(ids), "mcp_registry_mismatch")
            startup = perf_counter() - start
            results = {}
            for identifier in ids:
                now = perf_counter()
                response = await asyncio.wait_for(session.call_tool(
                    "compare_conversion", {"investigation_id": identifier},
                ), timeout=STEP_TIMEOUT)
                assert_check(not response.isError, "mcp_investigation_failed")
                pack = response.structuredContent
                assert_check(isinstance(pack, dict) and len(canonical_bytes(pack)) <= MAX_OUTPUT,
                             "mcp_output_contract")
                results[identifier] = {"pack": pack, "elapsed_seconds": perf_counter() - now}
            return results, startup


@contextmanager
def http_server(project: Path, registry: Path) -> Iterator[tuple[int, float]]:
    # Instantiate the real HTTP handler with OS-assigned ephemeral port, not a
    # mock; API acceptance is independent of the separately verified built UI.
    body = (
        "import sys; from serve_investigation import InvestigationServer; "
        "from pathlib import Path; "
        "server = InvestigationServer(0, Path('static'), registry_path=Path(sys.argv[1])); "
        "print(server.server_port, flush=True); server.serve_forever()"
    )
    static = project / "static"
    static.mkdir()
    (static / "index.html").write_text("<!doctype html><title>API acceptance only</title>")
    env = environment(project)
    env["PYTHONPATH"] += os.pathsep + str(project / "scripts")
    start = perf_counter()
    with subprocess.Popen(
        [sys.executable, "-c", body, str(registry)], cwd=project, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
    ) as process:
        try:
            assert process.stdout is not None
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                assert_check(bool(selector.select(timeout=20)), "http_startup_timeout")
            port_raw = process.stdout.readline(32).strip()
            assert_check(port_raw.isdigit(), "http_startup_failed")
            port = int(port_raw)
            assert_check(1024 <= port <= 65535, "http_port_invalid")
            yield port, perf_counter() - start
        finally:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def http_json(port: int, method: str, path: str, body: dict | None = None) -> dict:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=STEP_TIMEOUT)
    try:
        connection.request(method, path, body=None if body is None else canonical_bytes(body),
                           headers={} if body is None else {"Content-Type": "application/json"})
        response = connection.getresponse()
        assert_check(response.status == 200 and response.getheader("Cache-Control") == "no-store",
                     "http_response_refused")
        return _json(response.read(MAX_OUTPUT + 1))
    finally:
        connection.close()


def http_packs(project: Path, registry: Path, ids: list[str]) -> tuple[dict, float]:
    with http_server(project, registry) as (port, startup):
        listing = http_json(port, "GET", "/api/registry")
        assert_check(sorted(item["id"] for item in listing["investigations"]) == sorted(ids),
                     "http_registry_mismatch")
        results = {}
        for identifier in ids:
            start = perf_counter()
            pack = http_json(port, "POST", "/api/registered-investigation",
                             {"investigation_id": identifier})
            results[identifier] = {"pack": pack, "elapsed_seconds": perf_counter() - start}
        return results, startup


def check_parity(reference: dict, candidate: dict) -> None:
    assert_check(verify_pack(candidate)["valid"], "transport_pack_invalid")
    assert_check(canonical_bytes(candidate) == canonical_bytes(reference), "transport_content_mismatch")
    assert_check(candidate["pack_sha256"] == reference["pack_sha256"], "transport_digest_mismatch")


def check_oracle(pack: dict, expected: dict) -> None:
    """Compare claims against independently predeclared gold values, not the runner."""
    assert_check(verify_pack(pack)["valid"], "invalid_pack")
    assert_check(pack["result"]["status"] == expected["status"], "oracle_status_mismatch")
    claims = {claim["field"]: claim["value"] for claim in pack["result"]["claims"]}
    for field, value in expected["claims"].items():
        actual = claims.get(field)
        if type(value) is float:
            match = type(actual) in (float, int) and math.isclose(actual, value, rel_tol=0, abs_tol=1e-8)
        else:
            match = type(actual) is type(value) and actual == value
        assert_check(match, "oracle_claim_mismatch")
    # Validate all independent arithmetic and group counts, including those
    # not repeated in the short publication claim list.
    comparison = pack["result"]["evidence"][1]
    def compare_tree(actual: Any, gold: Any) -> None:
        if isinstance(gold, dict):
            assert_check(isinstance(actual, dict), "oracle_evidence_mismatch")
            for key, value in gold.items():
                compare_tree(actual.get(key), value)
        elif isinstance(gold, list):
            assert_check(isinstance(actual, list) and len(actual) == len(gold),
                         "oracle_evidence_mismatch")
            for observed, value in zip(actual, gold, strict=True):
                compare_tree(observed, value)
        elif type(gold) is float:
            assert_check(type(actual) in (float, int) and math.isclose(
                actual, gold, abs_tol=1e-8, rel_tol=0), "oracle_evidence_mismatch")
        else:
            assert_check(type(actual) is type(gold) and actual == gold, "oracle_evidence_mismatch")
    compare_tree(comparison, expected["comparison"])


def _copy_sources(project: Path) -> None:
    for name in ("src", "scripts"):
        shutil.copytree(ROOT / name, project / name, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", ".DS_Store",
        ))


def _report_environment() -> dict:
    java = subprocess.run(["java", "-version"], env=environment(ROOT), capture_output=True, timeout=5, check=True)
    java_line = java.stderr.decode("utf-8", errors="replace").splitlines()[0]
    return {"python": platform.python_version(), "system": platform.system(),
            "java": java_line, "pyyaml": version("PyYAML"),
            "architecture": platform.machine(), "spark": version("pyspark"),
            "mcp": version("mcp"), "source_files": {
                str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted([*(ROOT / "src/clickstream/investigation").glob("*.py"),
                                    *(ROOT / "scripts").glob("*investigation*.py"),
                                    *(ROOT / "src/clickstream/pipelines").glob("*.py"),
                                    ROOT / "scripts/run_evidence_pack_acceptance.py",
                                    ROOT / "scripts/generate_registry_fixture.py",
                                    ROOT / "examples/registry.synthetic-pipeline.json",
                                    ROOT / "requirements.investigation-mcp.txt",
                                    ROOT / "requirements.investigation-spark.txt",
                                    ROOT / "requirements.investigation-acceptance.txt"])
            }}


# The fixture generator owns the predeclared oracle and raw events. Acceptance
# owns only transport parity, verification and mutation detection.


def _fixture_project(project: Path) -> tuple[Path, dict, dict]:
    from generate_registry_fixture import EXPECTED, raw_event_oracle, write_fixture

    _copy_sources(project)
    raw = project / "data" / "raw"
    raw.mkdir(parents=True)
    csv_path = raw / "2027-Jan.csv"
    manifest = write_fixture(csv_path)
    registry = project / "registry.json"
    shutil.copyfile(ROOT / "examples/registry.synthetic-pipeline.json", registry)
    definitions = load_registry(registry)
    assert_check(set(definitions) == set(EXPECTED) and len(definitions) == 3,
                 "fixture_registry_mismatch")
    for identifier, definition in definitions.items():
        observed = raw_event_oracle(csv_path, definition["periods"])
        assert_check(canonical_bytes(observed) == canonical_bytes(EXPECTED[identifier]),
                     "raw_event_oracle_mismatch")
    config = {
        "paths": {"data_raw": "data/raw", "data_processed": "data/processed", "reports": "reports"},
        "dataset": {"months": ["2027-Jan"], "file_pattern": "{month}.csv"},
        "spark": {"master": "local[2]", "shuffle_partitions": 2, "timezone": "UTC"},
        "processing": {"overwrite": True, "max_days_per_run": 7},
    }
    # JSON is a subset of YAML. Never load an existing operator config.
    (project / "fixture-config.yaml").write_bytes(canonical_bytes(config))
    return registry, EXPECTED, manifest


def _mutate_selected_session(original: Path, destination: Path) -> float:
    _copy_sources(destination)
    before = original / "data/processed/session_features"
    after = destination / "data/processed/session_features"
    after.parent.mkdir(parents=True)
    # Copy only the generated features from the disposable project. Mutation
    # toggles one eligible non-converting AM session in the overlapping week.
    shutil.copytree(before, after)
    script = """
from pyspark.sql import SparkSession, functions as F
from pathlib import Path
import shutil
spark = (SparkSession.builder.master("local[2]").appName("synthetic-mutation")
         .config("spark.ui.enabled", "false")
         .config("spark.ui.showConsoleProgress", "false")
         .config("spark.driver.host", "127.0.0.1")
         .config("spark.driver.bindAddress", "127.0.0.1")
         .config("spark.sql.session.timeZone", "UTC")
         .config("spark.sql.shuffle.partitions", "2")
         .config("spark.sql.warehouse.dir", "warehouse")
         .config("spark.hadoop.fs.defaultFS", "file:///").getOrCreate())
try:
    target = Path("data/processed/session_features")
    replacement = target.with_name("mutated_features")
    df = spark.read.parquet(str(target))
    selected = df.where(
        (F.col("session_date") >= "2027-01-11") &
        (F.col("session_date") <= "2027-01-17") &
        (F.col("hour_of_day") < 12) & (F.col("purchase_in_session") == 0)
    ).orderBy("user_session").select("user_session").limit(1).collect()
    if len(selected) != 1:
        raise RuntimeError("no selectable synthetic row")
    match = F.col("user_session") == selected[0]["user_session"]
    (df.withColumn("purchase_in_session", F.when(match, F.lit(1))
                   .otherwise(F.col("purchase_in_session")))
       .withColumn("num_purchases", F.when(match, F.lit(1).cast("long"))
                   .otherwise(F.col("num_purchases")))
       .write.parquet(str(replacement)))
    shutil.rmtree(target)
    replacement.rename(target)
finally:
    spark.stop()
"""
    _, elapsed = run_command(destination, ["-c", script])
    return elapsed


def _claims_from_oracle(expected: dict) -> dict:
    return {"status": "verified", "comparison": expected, "claims": {
        "valid": True, "status": "verified",
        **{f"{period}.{field}": expected[period][field] for period in ("before", "after")
           for field in ("numerator", "denominator", "rate")},
        **{field: expected[field] for field in ("delta_pp", "within_pp", "mix_pp")},
        **{f"cohorts.{i}.delta_pp": c["delta_pp"] for i, c in enumerate(expected["cohorts"])},
    }}


def acceptance() -> dict:
    started = perf_counter()
    with tempfile.TemporaryDirectory(prefix="metric-evidence-acceptance-") as scratch:
        temp = Path(scratch)
        project = temp / "project"
        project.mkdir()
        registry, expected, manifest = _fixture_project(project)
        ids = sorted(expected)
        pipeline_timings = {}
        for module in ("to_parquet", "build_features"):
            _, elapsed = run_command(project, [
                "-m", "clickstream.pipelines." + module, "--config", "fixture-config.yaml",
            ])
            pipeline_timings[module] = elapsed
        cli_results: dict[str, Any] = {}
        for identifier in ids:
            artifact = temp / (identifier + ".json")
            pack, elapsed = cli(project, "run", "--registry", str(registry), "--investigation",
                                identifier, "--export", str(artifact))
            assert_check(artifact.read_bytes() == canonical_bytes(pack) + b"\n",
                         "export_bytes_mismatch")
            check_oracle(pack, _claims_from_oracle(expected[identifier]))
            cli_results[identifier] = {"pack": pack, "elapsed_seconds": elapsed}

        mcp_results, mcp_start = asyncio.run(mcp_packs(project, registry, ids))
        http_results, http_start = http_packs(project, registry, ids)
        comparisons = {}
        for identifier in ids:
            reference = cli_results[identifier]["pack"]
            for observed in (mcp_results[identifier], http_results[identifier]):
                check_parity(reference, observed["pack"])
                check_oracle(observed["pack"], _claims_from_oracle(expected[identifier]))
            comparisons[identifier] = {"cli": cli_results[identifier], "mcp": mcp_results[identifier],
                                       "http": http_results[identifier], "identical": True,
                                       "oracle": expected[identifier]}

        selected_id = "week-1-vs-2"
        original_pack = cli_results[selected_id]["pack"]
        artifact = temp / (selected_id + ".json")
        report, source_elapsed = cli(project, "verify", str(artifact), "--expected-sha256",
            original_pack["pack_sha256"], "--check-source", "--registry", str(registry))
        assert_check(report["source_verification"]["valid"] is True, "source_verification_failed")
        # A second real CLI run (new Spark) verifies deterministic reruns on
        # unchanged data independently of transport parity.
        repeated, repeat_elapsed = cli(project, "run", "--registry", str(registry),
                                       "--investigation", selected_id)
        check_parity(original_pack, repeated)

        mutation = temp / "changed"
        mutation.mkdir()
        mutation_elapsed = _mutate_selected_session(project, mutation)
        altered_registry = mutation / "registry.json"
        shutil.copyfile(registry, altered_registry)
        offline_report, offline_elapsed = cli(mutation, "verify", str(artifact),
                                              "--expected-sha256", original_pack["pack_sha256"])
        assert_check(offline_report["valid"] is True, "offline_verification_failed")
        _, changed_verify_elapsed = cli(mutation, "verify", str(artifact), "--check-source",
                                        "--registry", str(altered_registry), expected_failure=True)
        changed, changed_run_elapsed = cli(mutation, "run", "--registry", str(altered_registry),
                                           "--investigation", selected_id)
        assert_check(changed["result"]["status"] == "verified", "mutation_abstained")
        assert_check(changed["snapshot"]["row_count"] == original_pack["snapshot"]["row_count"]
                     and changed["snapshot"]["selected_input_sha256"]
                     != original_pack["snapshot"]["selected_input_sha256"]
                     and changed["pack_sha256"] != original_pack["pack_sha256"],
                     "mutation_not_detected")
        before = original_pack["result"]["evidence"][1]
        after = changed["result"]["evidence"][1]
        assert_check(after["before"]["numerator"] == before["before"]["numerator"]
                     and after["after"]["numerator"] == before["after"]["numerator"] + 1
                     and after["after"]["denominator"] == before["after"]["denominator"],
                     "mutation_count_mismatch")
        return {
            "schema_version": 1, "status": "passed", "environment": _report_environment(),
            "fixture": manifest, "pipeline_seconds": pipeline_timings,
            "fixture_config_sha256": hashlib.sha256(
                (project / "fixture-config.yaml").read_bytes()
            ).hexdigest(),
            "pipeline_summaries": {
                name: _json((project / "reports" / (name + "_summary.json")).read_bytes())
                for name in ("ingestion", "features")
            },
            "mcp_session_startup_seconds": mcp_start, "http_server_startup_seconds": http_start,
            "investigations": comparisons,
            "verification": {
                "unchanged": report, "source_seconds": source_elapsed,
                "repeat_seconds": repeat_elapsed, "repeat_pack_sha256": repeated["pack_sha256"],
                "mutation_seconds": mutation_elapsed, "offline_after_mutation": offline_report,
                "offline_seconds": offline_elapsed, "changed_source_rejected": True,
                "changed_source_verification_seconds": changed_verify_elapsed,
                "changed_pack": changed, "changed_run_seconds": changed_run_elapsed,
            },
            "elapsed_seconds": perf_counter() - started,
            "limitations": [
                "Synthetic raw events only; not production scale or business adoption.",
                "One cold Spark execution per transport request; elapsed times include startup and are not latency guarantees.",
                "HTTP handler exercised over loopback with a static placeholder, not a browser UI.",
                "Offline verification establishes consistency, not authenticity. Source verification checks the selected projection.",
                "No AI model calls, remote endpoints, or paid APIs.",
            ],
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", type=Path, help="new report file (no overwriting)")
    args = parser.parse_args()
    try:
        report = acceptance()
        encoded = canonical_bytes(report) + b"\n"
        assert_check(len(encoded) <= REPORT_LIMIT, "report_output_limit")
        if args.output is not None:
            # This report (nine raw packs) is larger than a single pack, so
            # use exclusive-create, private 0600 output and no overwrite.
            fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
        else:
            sys.stdout.buffer.write(encoded)
        return 0
    except AcceptanceError as exc:
        sys.stderr.write(json.dumps({"status": "failed", "error": str(exc)}) + "\n")
        return 1
    except Exception:
        sys.stderr.write('{"status":"failed","error":"acceptance_error"}\n')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
