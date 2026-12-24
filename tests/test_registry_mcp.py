"""Registry MCP integration via official stdio client; no model/network."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
import sys

import pytest

pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "serve_investigation_mcp.py"
sys.path.insert(0, str(ROOT / "scripts"))
import serve_investigation_mcp as adapter  # noqa: E402

SECRET = "PRIVATE-OPERATOR-TITLE"

def _definition(identifier, fixture="v2-01"):
    return {"id": identifier, "metric": "session_conversion_daypart_v1", "source": "synthetic", "fixture_id": fixture, "title": SECRET}


def _write(path, entries):
    path.write_text(json.dumps({"registry_version": 1, "investigations": entries}))


def test_real_registry_stdio_snapshot_and_pack(tmp_path):
    path = tmp_path / "registry.json"
    _write(path, [_definition("approved"), _definition("second", "v2-02")])

    async def run():
        parameters = StdioServerParameters(command=sys.executable, args=[str(SCRIPT), "--registry", str(path)])
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listing = (await session.list_tools()).tools
                by_name = {tool.name: tool for tool in listing}
                assert set(by_name) == {"list_investigations", "compare_conversion"}
                assert by_name["compare_conversion"].inputSchema["properties"]["investigation_id"]["enum"] == ["approved", "second"]
                assert by_name["compare_conversion"].annotations.readOnlyHint
                result = await session.call_tool("list_investigations", {})
                assert not result.isError
                assert result.structuredContent == {"investigations": [{"id": "approved", "source": "synthetic", "fixture_id": "v2-01"}, {"id": "second", "source": "synthetic", "fixture_id": "v2-02"}]}
                _write(path, [_definition("unapproved", "v2-03")])
                assert (await session.call_tool("list_investigations", {})).structuredContent == result.structuredContent
                for name, args in [("compare_conversion", {}), ("compare_conversion", {"investigation_id": "unapproved"}),
                                   ("compare_conversion", {"investigation_id": "approved", "sql": SECRET}),
                                   ("compare_conversion", {"investigation_id": []}), ("list_investigations", {"path": SECRET}),
                                   (SECRET, {})]:
                    rejected = await session.call_tool(name, args)
                    assert rejected.isError and SECRET not in rejected.model_dump_json()
                pack = await session.call_tool("compare_conversion", {"investigation_id": "approved"})
                assert not pack.isError, pack.content
                assert pack.structuredContent["definition"] == adapter.definition_contract(_definition("approved"))
                assert adapter.verify_pack(pack.structuredContent)["valid"]
                assert SECRET not in pack.model_dump_json() and str(ROOT) not in pack.model_dump_json()
                repeated = await session.call_tool("compare_conversion", {"investigation_id": "approved"})
                assert repeated.structuredContent == pack.structuredContent
    asyncio.run(run())


def test_rejects_mixed_registry_args(tmp_path):
    path = tmp_path / "registry.json"
    _write(path, [_definition("approved")])
    run = subprocess.run([sys.executable, str(SCRIPT), "--registry", str(path), "--case-id", "case-02"], capture_output=True)
    assert run.returncode == 2 and not run.stdout and str(path).encode() not in run.stderr


def test_parent_rejects_tampered_definition_and_timeout(tmp_path, monkeypatch):
    good = adapter.run_registered(_definition("approved"))
    other = tmp_path / "worker.py"
    other.write_text("import json; print(" + repr(json.dumps(good)) + ")")
    monkeypatch.setattr(adapter, "PACK_WORKER", other)
    with pytest.raises(adapter.AdapterError, match="invalid_evidence_response"):
        adapter.run_registered(_definition("different"))
    other.write_text("import time; time.sleep(120)")
    with pytest.raises(adapter.AdapterError, match="comparison_timeout"):
        adapter.run_registered(_definition("approved"), timeout=0.1)
    other.write_text("print('x' * 65537)")
    with pytest.raises(adapter.AdapterError, match="invalid_evidence_response"):
        adapter.run_registered(_definition("approved"))


def test_local_spark_registry_mcp_matches_cli(tmp_path, monkeypatch):
    from datetime import date
    import shutil
    import os

    sql = pytest.importorskip("pyspark.sql")
    T = pytest.importorskip("pyspark.sql.types")
    monkeypatch.setenv("PYSPARK_PYTHON", sys.executable)
    monkeypatch.setenv("PYSPARK_DRIVER_PYTHON", sys.executable)
    shutil.copytree(ROOT / "src", tmp_path / "src")
    shutil.copytree(ROOT / "scripts", tmp_path / "scripts")
    spark = (sql.SparkSession.builder.master("local[2]").appName("registry-mcp-fixture")
             .config("spark.ui.enabled", "false").config("spark.driver.host", "127.0.0.1")
             .config("spark.driver.bindAddress", "127.0.0.1").getOrCreate())
    try:
        schema = T.StructType([
            T.StructField("user_session", T.StringType()), T.StructField("session_date", T.DateType()),
            T.StructField("hour_of_day", T.IntegerType()), T.StructField("purchase_in_session", T.IntegerType()),
            T.StructField("num_purchases", T.LongType()),
        ])
        rows = [(f"{SECRET}-{day}-{hour}-{i}", day, hour, int(i < n), int(i < n))
                for day, n in [(date(2026, 1, 1), 6), (date(2026, 1, 8), 3)]
                for hour in (8, 16) for i in range(12)]
        spark.createDataFrame(rows, schema=schema).write.parquet(str(tmp_path / "data/processed/session_features"))
    finally:
        spark.stop()
    entry = {"id": "local", "metric": "session_conversion_daypart_v1", "source": "local_session_features",
             "periods": {"before": ["2026-01-01", "2026-01-01"], "after": ["2026-01-08", "2026-01-08"]}}
    path = tmp_path / "registry.json"
    _write(path, [entry])
    async def run():
        parameters = StdioServerParameters(command=sys.executable,
            args=[str(tmp_path / "scripts" / SCRIPT.name), "--registry", str(path)],
            env={key: os.environ[key] for key in ("JAVA_HOME", "SPARK_LOCAL_IP", "PYSPARK_PYTHON") if key in os.environ})
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await session.call_tool("compare_conversion", {"investigation_id": "local"})
    result = asyncio.run(run())
    assert not result.isError, result.content
    expected = subprocess.run([sys.executable, str(tmp_path / "scripts/investigation_pack.py"), "run",
                              "--registry", str(path), "--investigation", "local"], capture_output=True, check=True)
    assert result.structuredContent == json.loads(expected.stdout)
    assert SECRET not in result.model_dump_json() and str(tmp_path) not in result.model_dump_json()
    assert {c["field"]: c["value"] for c in result.structuredContent["result"]["claims"]}["delta_pp"] == pytest.approx(-25)
