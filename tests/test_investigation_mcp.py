"""Actual MCP SDK stdio round trips, with no model or network service."""
from __future__ import annotations

import asyncio
from datetime import date
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "serve_investigation_mcp.py"
CLI = ROOT / "scripts" / "investigate_conversion.py"
sys.path.insert(0, str(ROOT / "scripts"))
import serve_investigation_mcp as adapter  # noqa: E402

SECRET = "PRIVATE-CALLER-MARKER"


def _cli(args, script=CLI):
    process = subprocess.run(
        [sys.executable, str(script), *args], capture_output=True, check=True
    )
    return json.loads(process.stdout)


async def _roundtrip(args, *, script=SCRIPT, bad_calls=False):
    parameters = StdioServerParameters(
        command=sys.executable, args=[str(script), *args],
        env={key: os.environ[key] for key in ("JAVA_HOME", "SPARK_LOCAL_IP", "PYSPARK_PYTHON")
             if key in os.environ},
    )
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            initialized = await session.initialize()
            assert initialized.serverInfo.name == "metric-evidence-local"
            tools = (await session.list_tools()).tools
            assert len(tools) == 1
            tool = tools[0]
            assert tool.name == "compare_conversion"
            assert tool.inputSchema["additionalProperties"] is False
            assert not tool.inputSchema["properties"]
            assert tool.outputSchema is not None
            assert tool.annotations.readOnlyHint is True
            assert tool.annotations.openWorldHint is False
            result = await session.call_tool(tool.name, {})
            if bad_calls:
                for name, arguments in [
                    (tool.name, {"path": SECRET}),
                    (tool.name, {SECRET: "/etc/passwd"}),
                    (tool.name, {"mode": "multi"}),
                    (tool.name, {"sql": SECRET}),
                    (SECRET, {}),
                ]:
                    rejected = await session.call_tool(name, arguments)
                    assert rejected.isError
                    assert rejected.structuredContent is None
                    assert SECRET not in rejected.model_dump_json()
                    assert rejected.content[0].text in {"invalid_arguments", "unknown_tool"}
                assert (await session.call_tool(tool.name, {})).structuredContent == result.structuredContent
            return result


@pytest.mark.parametrize("case", ["case-02", "case-06", "case-09"])
def test_real_stdio_matches_cli_valid_and_abstained(case):
    args = ["--case-id", case]
    result = asyncio.run(_roundtrip(args, bad_calls=True))
    assert not result.isError
    assert result.structuredContent == _cli(args)
    assert json.loads(result.content[0].text) == result.structuredContent
    assert result.structuredContent["status"] == ("verified" if case == "case-02" else "abstained")
    raw = result.model_dump_json()
    assert all(value not in raw for value in ('"rows"', '"session_id"', '"raw_output"', SECRET, str(ROOT)))


@pytest.mark.parametrize("args", [
    ["--path", SECRET], ["--mode", "multi"], ["--prompt", SECRET],
    ["--case-id", SECRET], ["--local-features"], ["--before-start", SECRET],
    ["--local-features", "--case-id", "case-02"],
    ["--local-features", "--before-start", "2026-01-01", "--before-end", "2026-01-03",
     "--after-start", "2026-01-03", "--after-end", "2026-01-08"],
])
def test_operator_argument_rejection(args):
    with pytest.raises(adapter.CliError):
        adapter.operator_args(args)
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, timeout=5
    )
    assert completed.returncode == 2 and not completed.stdout
    assert SECRET.encode() not in completed.stderr


def test_default_and_explicit_operator_selection():
    assert adapter.operator_args([]) == ["--case-id", "case-02"]
    args = [
        "--local-features", "--before-start", "2026-01-01", "--before-end", "2026-01-02",
        "--after-start", "2026-01-08", "--after-end", "2026-01-09",
    ]
    assert adapter.operator_args(args) == args


def test_timeout_and_child_error_do_not_leak(tmp_path, monkeypatch):
    child = tmp_path / "fake_cli.py"
    monkeypatch.setattr(adapter, "CLI", child)
    child.write_text(f"import time; print({SECRET!r}, flush=True); time.sleep(120)")
    t = time.monotonic()
    with pytest.raises(adapter.AdapterError, match="^comparison_timeout$"):
        adapter.run_comparison(["--case-id", "case-02"], timeout=0.1)
    assert time.monotonic() - t < 3
    child.write_text(f"import sys; print({SECRET!r}, file=sys.stderr); sys.exit(1)")
    with pytest.raises(adapter.AdapterError, match="^comparison_failed$"):
        adapter.run_comparison(["--case-id", "case-02"])
    child.write_text(f"print({SECRET!r})")
    with pytest.raises(adapter.AdapterError, match="^comparison_failed$"):
        adapter.run_comparison(["--case-id", "case-02"])


def test_child_environment_excludes_credentials_and_endpoint(monkeypatch):
    for name in ("OPENAI_API_KEY", "OLLAMA_HOST", "AWS_SECRET_ACCESS_KEY", "PYTHONPATH", "SPARK_CONF_DIR"):
        monkeypatch.setenv(name, SECRET)
        assert name not in adapter._child_environment()
    child = adapter._child_environment()
    assert child["SPARK_LOCAL_IP"] == "127.0.0.1"
    assert child["PYSPARK_PYTHON"] == sys.executable


def test_output_boundary_rejects_unexpected_text_or_fields():
    result = _cli(["--case-id", "case-02"])
    result["evidence"][0]["issues"][SECRET] = 1
    with pytest.raises(adapter.AdapterError, match="^invalid_evidence_response$"):
        adapter._validate_payload(result, ["--case-id", "case-02"])
    result = _cli(["--case-id", "case-02"])
    result["claims"][0]["value"] = SECRET
    with pytest.raises(adapter.AdapterError, match="^invalid_evidence_response$"):
        adapter._validate_payload(result, ["--case-id", "case-02"])
    result = _cli(["--case-id", "case-02"])
    result["claims"][2]["value"] = 42  # typed but not the aggregate evidence value
    with pytest.raises(adapter.AdapterError, match="^invalid_evidence_response$"):
        adapter._validate_payload(result, ["--case-id", "case-02"])
    for mutate in (
        lambda p: p["claims"][2].update(evidence_id="comparison:" + "0" * 24),
        lambda p: p["evidence"][0].update(valid=False),
        lambda p: p["evidence"][1]["before"].update(window=["2026-01-01", "2026-01-02"]),
    ):
        result = _cli(["--case-id", "case-02"])
        mutate(result)
        with pytest.raises(adapter.AdapterError, match="^invalid_evidence_response$"):
            adapter._validate_payload(result, ["--case-id", "case-02"])


def test_duplicate_child_json_keys_rejected(tmp_path, monkeypatch):
    child = tmp_path / "fake_cli.py"
    child.write_text("print(" + repr('{"status":"verified","status":"abstained"}') + ")")
    monkeypatch.setattr(adapter, "CLI", child)
    with pytest.raises(adapter.AdapterError, match="^comparison_failed$"):
        adapter.run_comparison(["--case-id", "case-02"])




def test_explicit_local_spark_mcp_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("PYSPARK_PYTHON", sys.executable)
    monkeypatch.setenv("PYSPARK_DRIVER_PYTHON", sys.executable)
    sql = pytest.importorskip("pyspark.sql")
    T = pytest.importorskip("pyspark.sql.types")
    # Isolated disposable copy of project source, no production data.
    shutil.copytree(ROOT / "src", tmp_path / "src")
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts")
    spark = (
        sql.SparkSession.builder.master("local[2]").appName("mcp-fixture")
        .config("spark.ui.enabled", "false")
        .config("spark.driver.host", "127.0.0.1")
        .config("spark.driver.bindAddress", "127.0.0.1")
        .config("spark.sql.warehouse.dir", str(tmp_path / "warehouse"))
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    try:
        schema = T.StructType([
            T.StructField("user_session", T.StringType()),
            T.StructField("session_date", T.DateType()),
            T.StructField("hour_of_day", T.IntegerType()),
            T.StructField("purchase_in_session", T.IntegerType()),
            T.StructField("num_purchases", T.LongType()),
        ])
        rows = []
        for day, n in [(date(2026, 1, 1), 6), (date(2026, 1, 8), 3)]:
            for hour in (8, 16):
                for i in range(12):
                    converted = int(i < n)
                    rows.append((f"{SECRET}-{day}-{hour}-{i}", day, hour, converted, converted))
        target = tmp_path / "data" / "processed" / "session_features"
        spark.createDataFrame(rows, schema=schema).write.parquet(str(target))
    finally:
        spark.stop()
    args = [
        "--local-features", "--before-start", "2026-01-01", "--before-end", "2026-01-01",
        "--after-start", "2026-01-08", "--after-end", "2026-01-08",
    ]
    # Child Spark is launched inside MCP's existing CLI, with real protocol.
    result = asyncio.run(_roundtrip(args, script=tmp_path / "scripts" / SCRIPT.name))
    assert not result.isError
    assert result.structuredContent == _cli(args, tmp_path / "scripts" / CLI.name)
    fields = {claim["field"]: claim["value"] for claim in result.structuredContent["claims"]}
    assert fields["delta_pp"] == pytest.approx(-25)
    assert SECRET not in result.model_dump_json()
    assert str(tmp_path) not in result.model_dump_json()
    assert result.structuredContent["source"] == "local_session_features"
    # The existing loader refuses a symlinked export, surfaced as a safe error.
    original = target.with_name("elsewhere")
    target.rename(original)
    target.symlink_to(original, target_is_directory=True)
    failed = asyncio.run(_roundtrip(args, script=tmp_path / "scripts" / SCRIPT.name))
    assert failed.isError and failed.content[0].text == "comparison_failed"
    assert str(tmp_path) not in failed.model_dump_json()
