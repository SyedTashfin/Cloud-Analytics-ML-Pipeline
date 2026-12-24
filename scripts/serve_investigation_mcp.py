#!/usr/bin/env python3
"""Read-only, local stdio MCP adapter for a single operator-selected comparison."""
from __future__ import annotations

import argparse
from copy import deepcopy
import asyncio
import json
import logging
from pathlib import Path
import os
import signal
import subprocess
import sys
import tempfile
from typing import Any

import anyio
from jsonschema import validate
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from investigate_conversion import (
    CliError,
    _CASE_IDS,
    _periods,
)

from clickstream.investigation.metrics import (  # noqa: E402
    APPROVED_QUESTION,
    validate_complete_packet_claims,
)

from clickstream.investigation.registry import (  # noqa: E402
    RegistryError, canonical_bytes, definition_contract, load_registry,
)
from clickstream.investigation.packs import verify_pack  # noqa: E402

CLI = Path(__file__).resolve().with_name("investigate_conversion.py")
PACK_WORKER = CLI.with_name("run_investigation_pack_worker.py")
MAX_PACK_BYTES = 64 * 1024

TIMEOUT_SECONDS = 90
MAX_RESULT_BYTES = 16_384
TOOL_NAME = "compare_conversion"


def _object(**properties: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _enum(*values: Any) -> dict[str, Any]:
    return {"enum": list(values)}


_ID = {"type": "string", "pattern": r"^(quality|comparison|summary):[0-9a-f]{24}$"}
_COUNT = {"type": "integer", "minimum": 0, "maximum": 10_000}
_NUM = {"type": "number", "minimum": -100, "maximum": 100}
_DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}
_WINDOW = {"type": "array", "items": _DATE, "minItems": 2, "maxItems": 2}
_STATUS = _enum("verified", "abstained")
_REASON = _enum(None, "invalid_data", "insufficient_sessions")
_PERIODS = _object(before=_WINDOW, after=_WINDOW)
_ISSUES = (
    "invalid_periods", "invalid_case_id", "invalid_question", "missing_rows",
    "row_limit_exceeded", "invalid_row", "invalid_session_id", "duplicate_session",
    "invalid_session_date", "outside_periods", "invalid_hour", "invalid_purchase_label",
    "invalid_purchase_count", "purchase_label_mismatch",
)
_QUALITY = _object(
    evidence_id=_ID,
    kind=_enum("quality"),
    valid={"type": "boolean"},
    issues={
        "type": "object",
        "properties": {issue: _COUNT for issue in _ISSUES},
        "additionalProperties": False,
    },
    row_count=_COUNT,
    in_window_count=_COUNT,
    cohort_counts=_object(
        before=_object(am=_COUNT, pm=_COUNT),
        after=_object(am=_COUNT, pm=_COUNT),
    ),
)
_SUMMARY = _object(
    evidence_id=_ID, kind=_enum("summary"), period=_enum("before", "after"),
    cohort=_enum("all", "am", "pm"), status=_enum("verified"), reason=_enum(None),
    window=_WINDOW, numerator=_COUNT, denominator=_COUNT,
    rate={"type": "number", "minimum": 0, "maximum": 1},
)
_COHORT = _object(
    cohort=_enum("am", "pm"), before=_SUMMARY, after=_SUMMARY,
    delta_pp=_NUM, within_pp=_NUM, mix_pp=_NUM,
)
_VERIFIED_COMPARISON = _object(
    evidence_id=_ID, kind=_enum("comparison"), status=_enum("verified"),
    reason=_enum(None), before=_SUMMARY, after=_SUMMARY, delta_pp=_NUM,
    cohorts={"type": "array", "items": _COHORT, "minItems": 2, "maxItems": 2},
    within_pp=_NUM, mix_pp=_NUM,
)
_ABSTAINED_COMPARISON = _object(
    evidence_id=_ID, kind=_enum("comparison"), status=_enum("abstained"),
    reason=_enum("invalid_data", "insufficient_sessions"),
)
_FIELDS = (
    "valid", "status", "before.numerator", "before.denominator", "before.rate",
    "after.numerator", "after.denominator", "after.rate", "delta_pp", "within_pp",
    "mix_pp", "cohorts.0.delta_pp", "cohorts.1.delta_pp",
)
OUTPUT_SCHEMA = _object(
    case_id=_enum(*_CASE_IDS, "local-session-features"),
    source=_enum("synthetic", "local_session_features"), mode=_enum("baseline"),
    question=_enum(APPROVED_QUESTION), periods=_PERIODS, status=_STATUS, reason=_REASON,
    claims={
        "type": "array",
        "maxItems": len(_FIELDS),
        "items": _object(
            evidence_id=_ID,
            field=_enum(*_FIELDS),
            value={"anyOf": [{"type": "boolean"}, _COUNT, _NUM, _STATUS]},
        ),
    },
    evidence={
        "type": "array",
        "prefixItems": [_QUALITY, {"oneOf": [_VERIFIED_COMPARISON, _ABSTAINED_COMPARISON]}],
        "items": False,
        "minItems": 2,
        "maxItems": 2,
    },
)

# Explicit modern JSON Schema dialect to keep prefixItems semantics.
OUTPUT_SCHEMA["$schema"] = "https://json-schema.org/draft/2020-12/schema"


class AdapterError(Exception):
    """Fixed safe code; no caller input or child process text."""


class Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> None:
        raise CliError("invalid_arguments")


def operator_args(argv: list[str] | None = None) -> list[str]:
    parser = Parser(description=__doc__, allow_abbrev=False)
    sources = parser.add_mutually_exclusive_group()
    sources.add_argument("--case-id", choices=_CASE_IDS)
    sources.add_argument("--local-features", action="store_true")
    for flag in ("before-start", "before-end", "after-start", "after-end"):
        parser.add_argument(f"--{flag}")
    args = parser.parse_args(argv)
    periods = _periods(args)
    if periods is None:
        return ["--case-id", args.case_id or "case-02"]
    return [
        "--local-features",
        "--before-start", periods["before"][0],
        "--before-end", periods["before"][1],
        "--after-start", periods["after"][0],
        "--after-end", periods["after"][1],
    ]


def _validate_payload(payload: Any, selected: list[str]) -> dict[str, Any]:
    try:
        # Refuse unknown fields or arbitrary text even if the child contract changes.
        validate(payload, OUTPUT_SCHEMA)
        case_id = selected[1] if selected[0] == "--case-id" else "local-session-features"
        source = "synthetic" if selected[0] == "--case-id" else "local_session_features"
        if payload["case_id"] != case_id or payload["source"] != source:
            raise ValueError
        if source == "local_session_features" and payload["periods"] != {
            "before": [selected[2], selected[4]],
            "after": [selected[6], selected[8]],
        }:
            raise ValueError
        comparison = payload["evidence"][1]
        if comparison["status"] != payload["status"] or comparison["reason"] != payload["reason"]:
            raise ValueError
        if not validate_complete_packet_claims(
            {"evidence": payload["evidence"]}, payload["claims"]
        )["valid"]:
            raise ValueError
        # Check projection fidelity to the CLI's aggregate evidence; this is
        # not a second independent calculation of conversion.
        quality = payload["evidence"][0]
        if quality["valid"] != (payload["reason"] != "invalid_data"):
            raise ValueError
        if payload["status"] == "verified":
            if [entry["cohort"] for entry in comparison["cohorts"]] != ["am", "pm"]:
                raise ValueError
            for cohort, entry in [
                ("all", comparison),
                *((entry["cohort"], entry) for entry in comparison["cohorts"]),
            ]:
                for period in ("before", "after"):
                    summary = entry[period]
                    if (
                        summary["window"] != payload["periods"][period]
                        or summary["period"] != period
                        or summary["cohort"] != cohort
                    ):
                        raise ValueError
        for claim in payload["claims"]:
            field = claim["field"]
            record = quality if field == "valid" else comparison
            expected: Any = record
            for part in field.split("."):
                expected = expected[int(part)] if isinstance(expected, list) else expected[part]
            if (
                claim["evidence_id"] != record["evidence_id"]
                or type(claim["value"]) is not type(expected)
                or claim["value"] != expected
            ):
                raise ValueError
    except Exception:
        raise AdapterError("invalid_evidence_response") from None
    return payload


def _reject_constant(_value: str) -> None:
    raise ValueError


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _child_environment() -> dict[str, str]:
    # The deterministic CLI needs no API keys, model endpoint or cloud
    # credentials. Retain only runtime basics and local PySpark necessities.
    approved = (
        "PATH", "JAVA_HOME", "HOME", "USER", "LOGNAME",
        "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "LC_CTYPE",
    )
    env = {key: os.environ[key] for key in approved if key in os.environ}
    env.update(
        SPARK_LOCAL_IP="127.0.0.1",
        PYSPARK_PYTHON=sys.executable,
        PYSPARK_DRIVER_PYTHON=sys.executable,
        PYTHONNOUSERSITE="1",
    )
    return env


def run_comparison(selected: list[str], *, timeout: float = TIMEOUT_SECONDS) -> dict[str, Any]:
    """Reuse the existing baseline CLI; never accept an agent-controlled command."""
    try:
        with tempfile.TemporaryFile() as output:
            # stdout is MCP's transport. All child output is isolated; Spark logs
            # never reach either MCP JSON-RPC or client-facing error messages.
            with subprocess.Popen(
                [sys.executable, str(CLI), *selected, "--mode", "baseline"],
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
                start_new_session=True, env=_child_environment(),
            ) as child:
                try:
                    code = child.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    # Spark starts a JVM beneath the child. Stop the process
                    # group rather than leaving work running after timeout.
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    child.wait()
                    raise AdapterError("comparison_timeout") from None
                if code != 0:
                    raise AdapterError("comparison_failed")
            output.seek(0)
            raw = output.read(MAX_RESULT_BYTES + 1)
            if len(raw) > MAX_RESULT_BYTES:
                raise AdapterError("invalid_evidence_response")
            payload = json.loads(raw, parse_constant=_reject_constant, object_pairs_hook=_unique_pairs)
            return _validate_payload(payload, selected)
    except AdapterError:
        raise
    except Exception:
        raise AdapterError("comparison_failed") from None


def _error(code: str) -> types.CallToolResult:
    return types.CallToolResult(
        isError=True, content=[types.TextContent(type="text", text=code)]
    )


def create_server(selected: list[str]) -> Server:
    server = Server("metric-evidence-local")
    lock = asyncio.Lock()

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name=TOOL_NAME,
                description=(
                    "Compare session conversion for the operator-selected periods, "
                    "AM/PM cohorts and traffic mix. Returns aggregate evidence or "
                    "abstains. No causal inference or model execution."
                ),
                inputSchema=_object(),
                outputSchema=OUTPUT_SCHEMA,
                annotations=types.ToolAnnotations(
                    readOnlyHint=True, destructiveHint=False,
                    idempotentHint=True, openWorldHint=False,
                ),
            )
        ]

    # SDK validation messages may echo unrecognized argument names. Validate
    # the zero-argument schema here and respond with a fixed error code.
    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict[str, Any]) -> Any:
        if name != TOOL_NAME:
            return _error("unknown_tool")
        if arguments != {}:
            return _error("invalid_arguments")
        if lock.locked():
            return _error("comparison_busy")
        async with lock:
            try:
                # The child has a hard deadline; keep protocol service responsive.
                return await anyio.to_thread.run_sync(run_comparison, selected)
            except AdapterError as exc:
                return _error(str(exc))
            except Exception:
                return _error("comparison_failed")

    return server



# Registry-specific schema is separate; the legacy output contract is unchanged.
_DEF_ID = {"type": "string", "pattern": r"^[a-z][a-z0-9-]{0,47}$"}
_FIXTURES = _enum(*(f"v2-{i:02}" for i in range(1, 13)))
_METRIC = _enum("session_conversion_daypart_v1")
_HASH = {"type": "string", "pattern": r"^[a-f0-9]{64}$"}
_DEFINITION = {"oneOf": [
    _object(id=_DEF_ID, metric=_METRIC, source=_enum("synthetic"), fixture_id=_FIXTURES),
    _object(id=_DEF_ID, metric=_METRIC, source=_enum("local_session_features"), periods=_PERIODS),
]}
_LIST_ENTRY = {"oneOf": [
    _object(id=_DEF_ID, source=_enum("synthetic"), fixture_id=_FIXTURES),
    _object(id=_DEF_ID, source=_enum("local_session_features"), periods=_PERIODS),
]}
_LIST_SCHEMA = _object(investigations={"type": "array", "items": _LIST_ENTRY, "minItems": 1, "maxItems": 16})
_PACK_RESULT = deepcopy(OUTPUT_SCHEMA)
_PACK_RESULT["properties"]["case_id"] = _enum(*(f"v2-{i:02}" for i in range(1, 13)), "local-session-features")
_PACK_SCHEMA = _object(
    schema_version=_enum(1), definition=_DEFINITION, definition_sha256=_HASH,
    snapshot=_object(kind=_enum("synthetic", "local_session_features"), row_count=_COUNT, selected_input_sha256=_HASH),
    calculation=_object(metric_id=_METRIC, version=_enum(1), source_hashes={"oneOf": [
        _object(**{"metrics.py": _HASH, "spark_input.py": _HASH, "registry.py": _HASH, "packs.py": _HASH}),
        _object(**{"metrics.py": _HASH, "spark_input.py": _HASH, "registry.py": _HASH, "packs.py": _HASH, "fixtures_v2.py": _HASH}),
    ]}), result=_PACK_RESULT, pack_sha256=_HASH,
)
_PACK_SCHEMA["$schema"] = "https://json-schema.org/draft/2020-12/schema"


def registry_args(argv: list[str]) -> dict[str, dict]:
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--registry", required=True)
    args = parser.parse_args(argv)
    try:
        return {key: definition_contract(value) for key, value in load_registry(args.registry).items()}
    except RegistryError:
        raise CliError("registry_refused") from None


def run_registered(definition: dict, *, timeout: float = TIMEOUT_SECONDS) -> dict:
    """Fixed subprocess, no registry path or model-controlled argv."""
    try:
        contract = definition_contract(definition)
        with tempfile.TemporaryFile() as output:
            with subprocess.Popen(
                [sys.executable, str(PACK_WORKER)], stdin=subprocess.PIPE, stdout=output,
                stderr=subprocess.DEVNULL, start_new_session=True, env=_child_environment(),
            ) as child:
                try:
                    child.communicate(canonical_bytes(contract), timeout=timeout)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    child.communicate()
                    raise AdapterError("comparison_timeout") from None
                if child.returncode != 0:
                    raise AdapterError("comparison_failed")
            output.seek(0)
            raw = output.read(MAX_PACK_BYTES + 1)
        if len(raw) > MAX_PACK_BYTES:
            raise AdapterError("invalid_evidence_response")
        try:
            payload = json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
            validate(payload, _PACK_SCHEMA)
            if payload["definition"] != contract or not verify_pack(payload)["valid"]:
                raise ValueError
        except Exception:
            raise AdapterError("invalid_evidence_response") from None
        return payload
    except AdapterError:
        raise
    except Exception:
        raise AdapterError("comparison_failed") from None


def create_registry_server(registry: dict[str, dict]) -> Server:
    # Copy canonical definitions once; a later file change cannot grant access.
    approved = {key: definition_contract(value) for key, value in registry.items()}
    if any(key != definition["id"] for key, definition in approved.items()):
        raise AdapterError("registry_refused")
    server = Server("metric-evidence-local")
    lock = asyncio.Lock()
    annotations = types.ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(name="list_investigations", description="List approved local investigation identifiers and source selectors.",
                       inputSchema=_object(), outputSchema=_LIST_SCHEMA, annotations=annotations),
            types.Tool(name=TOOL_NAME, description="Compare session conversion for an approved investigation. Aggregate evidence pack only; no model, writes or causal claims.",
                       inputSchema=_object(investigation_id=_enum(*approved)), outputSchema=_PACK_SCHEMA, annotations=annotations),
        ]

    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict[str, Any]) -> Any:
        if name == "list_investigations":
            if arguments != {}:
                return _error("invalid_arguments")
            return {"investigations": [deepcopy({k: v for k, v in entry.items() if k != "metric"}) for entry in approved.values()]}
        if name != TOOL_NAME:
            return _error("unknown_tool")
        if not isinstance(arguments, dict) or set(arguments) != {"investigation_id"} or not isinstance(arguments["investigation_id"], str):
            return _error("invalid_arguments")
        key = arguments["investigation_id"]
        if key not in approved:
            return _error("unknown_investigation")
        if lock.locked():
            return _error("comparison_busy")
        async with lock:
            try:
                return await anyio.to_thread.run_sync(run_registered, approved[key])
            except AdapterError as exc:
                return _error(str(exc))
            except Exception:
                return _error("comparison_failed")
    return server


async def serve_registry(registry: dict[str, dict]) -> None:
    server = create_registry_server(registry)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())

async def serve(selected: list[str]) -> None:
    server = create_server(selected)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def main(argv: list[str] | None = None) -> int:
    try:
        actual = sys.argv[1:] if argv is None else argv
        # The SDK may log unknown tool names or malformed requests verbatim.
        # Keep server-side diagnostics fixed and avoid retaining caller input.
        logging.disable(logging.CRITICAL)
        if any(arg.split("=", 1)[0] == "--registry" for arg in actual):
            asyncio.run(serve_registry(registry_args(actual)))
        else:
            asyncio.run(serve(operator_args(actual)))
        return 0
    except CliError as exc:
        print(f"investigation MCP: {exc}", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        return 0
    except Exception:
        print("investigation MCP: server_failed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
