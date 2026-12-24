#!/usr/bin/env python3
"""Loopback-only operator UI, with explicit synthetic runs and safe evidence.

Build the front end first (`cd web && npm ci && npm run build`). The HTTP
interface supports synthetic scenarios by default. An explicit operator
registry enables only approved deterministic aggregate investigations.
No arbitrary data paths, queries, or uploads are accepted. Static replay
is deployable independently of this local-only server.
"""

from __future__ import annotations

import argparse
import json
import math
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import sys
from threading import Lock
from time import monotonic
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "web" / "dist"
sys.path.insert(0, str(ROOT / "src"))

from clickstream.investigation.fixtures_v2 import (  # noqa: E402
    EXPECTED_SCENARIO,
    EXPECTED_STATUS,
    frozen_cases,
)
from clickstream.investigation.metrics import (  # noqa: E402
    deterministic_baseline,
    evidence_packet,
    validate_complete_packet_claims,
)

MODES = ("baseline", "single", "multi")
MAX_BODY_BYTES = 2048
MAX_STATIC_BYTES = 8 * 1024 * 1024
SAFE_SEGMENT = re.compile(r"[A-Za-z0-9_.-]+\Z")
STATIC_SUFFIXES = {
    ".html",
    ".js",
    ".css",
    ".json",
    ".svg",
    ".png",
    ".webp",
    ".ico",
    ".woff",
    ".woff2",
    ".ttf",
    ".avif",
}
REASONS = {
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
    "worker_role_mismatch",
    "unsupported_decision",
    "unsupported_decision_selection",
    "worker_trace_mismatch",
    "selection_projection_mismatch",
    "investigation_abstained",
}
WORKER_REASONS = {
    "evidence_ready",
    "quality_issue",
    "insufficient_evidence",
    "invalid_worker_configuration",
    "incomplete_evidence_collection",
    "unexpected_decision_tool_call",
    "invalid_decision_json",
    "invalid_decision_shape",
    "invalid_decision_grammar",
    "invalid_selection_ids",
    "inconsistent_decision_status",
    "duplicate_selection",
    "incomplete_or_unobserved_selection",
    "worker_execution_failed",
    "worker_input_or_runtime_error",
    "packet_serialization_error",
    "packet_limit_exceeded",
    "worker_spawn_error",
    "worker_timeout",
    "worker_exit_or_output_limit",
    "worker_protocol_error",
    "worker_contract_error",
}
ROLE_TOOLS = {
    "single": {("read_quality", "E01"), ("compare_rates", "E08")},
    "analyst": {("compare_rates", "E08")},
    "verification": {("read_quality", "E01")},
}
ROLE_ORDER = {
    "baseline": [],
    "single": ["single"],
    "multi": ["analyst", "verification"],
}


class ReportError(ValueError):
    """Result failed the public-report contract (no untrusted error details)."""


def scenarios() -> list[dict[str, str]]:
    return [
        {
            "case_id": case_id,
            "label": EXPECTED_SCENARIO[case_id],
            "expected_status": status,
        }
        for case_id, status in EXPECTED_STATUS.items()
    ]


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def strict_json(raw: bytes) -> Any:
    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_json_object,
        parse_constant=lambda _value: (_ for _ in ()).throw(
            ValueError("invalid constant")
        ),
    )


def _number(value: Any, *, integer: bool = False) -> int | float | None:
    if value is None:
        return None
    if type(value) not in ((int,) if integer else (int, float)):
        raise ReportError("invalid telemetry")
    try:
        valid = value >= 0 and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid:
        raise ReportError("invalid telemetry")
    return value


def _worker_summary(worker: dict[str, Any], packet_ids: set[str]) -> dict[str, Any]:
    role, status, reason = (
        worker.get("role"),
        worker.get("status"),
        worker.get("reason_code"),
    )
    if (
        not isinstance(role, str)
        or role not in ROLE_TOOLS
        or status not in {"ok", "abstain", "error"}
    ):
        raise ReportError("invalid worker identity")
    if not isinstance(reason, str) or reason not in WORKER_REASONS:
        # Never pass free-form error strings to the browser.
        if status != "error":
            raise ReportError("invalid worker status")
        reason = "worker_error"
    observed = worker.get("evidence_ids", [])
    selected = worker.get("selected_evidence_ids", [])
    if not all(
        isinstance(ids, list)
        and len(ids) <= 8
        and all(isinstance(eid, str) and eid in packet_ids for eid in ids)
        for ids in (observed, selected)
    ):
        raise ReportError("invalid evidence references")
    if not set(selected).issubset(observed):
        raise ReportError("unobserved worker reference")
    trace = worker.get("tool_trace", [])
    if not isinstance(trace, list) or len(trace) > 8:
        raise ReportError("invalid trace")
    clean_trace = []
    for entry in trace:
        if not isinstance(entry, dict) or set(entry) != {"tool", "alias"}:
            raise ReportError("invalid trace")
        tool, alias = entry["tool"], entry["alias"]
        if (
            not isinstance(tool, str)
            or not isinstance(alias, str)
            or (tool, alias) not in ROLE_TOOLS[role]
        ):
            raise ReportError("invalid trace")
        clean_trace.append({"tool": tool, "alias": alias})
    calls = _number(worker.get("model_calls"), integer=True)
    if calls is not None and calls > 6:
        raise ReportError("worker exceeded call budget")
    return {
        "role": role,
        "status": status,
        "reason_code": reason,
        "model_calls": calls,
        "prompt_tokens": _number(worker.get("prompt_tokens"), integer=True),
        "completion_tokens": _number(worker.get("completion_tokens"), integer=True),
        "elapsed_seconds": _number(worker.get("elapsed_seconds")),
        "tool_trace": clean_trace,
        "evidence_ids": list(observed),
        "selected_evidence_ids": list(selected),
    }


def build_public_report(
    case: dict[str, Any],
    mode: str,
    result: dict[str, Any],
    *,
    execution: str,
    telemetry: dict[str, Any],
) -> dict[str, Any]:
    """Revalidate publication and project only trusted facts + typed metadata."""
    if mode not in MODES or execution not in {"local_live", "recorded_replay"}:
        raise ReportError("invalid mode")
    packet = evidence_packet(case)
    baseline = deterministic_baseline(case)
    if (
        result.get("case_id", packet["case_id"]) != packet["case_id"]
        or result.get("mode", mode) != mode
    ):
        raise ReportError("result identity mismatch")
    status, claims, reason = (
        result.get("status"),
        result.get("claims"),
        result.get("reason"),
    )
    if status not in {"verified", "abstained"} or not isinstance(claims, list):
        raise ReportError("invalid status")
    if reason is not None and (not isinstance(reason, str) or reason not in REASONS):
        if status != "abstained":
            raise ReportError("invalid reason")
        reason = "investigation_abstained"
    if status == "verified":
        if (
            baseline["status"] != "verified"
            or not validate_complete_packet_claims(packet, claims)["valid"]
        ):
            raise ReportError("unverified publication")
    elif claims:
        if (
            baseline["status"] != "abstained"
            or not validate_complete_packet_claims(packet, claims)["valid"]
        ):
            raise ReportError("unverified abstention")
    worker_results = result.get("workers", [])
    if not isinstance(worker_results, list) or not all(
        isinstance(worker, dict) for worker in worker_results
    ):
        raise ReportError("invalid worker result")
    packet_ids = {entry["evidence_id"] for entry in packet["evidence"]}
    workers = []
    trace_redacted = False
    for worker in worker_results:
        try:
            workers.append(_worker_summary(worker, packet_ids))
        except (ReportError, TypeError, ValueError):
            if status != "abstained":
                raise ReportError("unsafe worker trace") from None
            # A rejected worker may carry malformed evidence/trace metadata.
            # Preserve the safe abstention and disclose missing trace rather
            # than echoing arbitrary aliases, roles, or model strings.
            trace_redacted = True
    roles = [worker["role"] for worker in workers]
    expected_roles = ROLE_ORDER[mode]
    # The measured research run deliberately exercised invalid inputs; live
    # production instead requires no agents after a deterministic quality gate.
    if execution == "local_live" and baseline["status"] == "abstained":
        expected_roles = []
        if worker_results:
            raise ReportError("quality gate dispatched workers")
    if status == "verified":
        if roles != expected_roles or any(
            worker["status"] != "ok" for worker in workers
        ):
            raise ReportError("worker did not verify")
        if mode != "baseline":
            # Defense in depth: complete numeric claims are not sufficient.
            # Recheck actual worker decisions, selected aliases and tool traces.
            from clickstream.investigation.orchestration import evaluate_workers

            try:
                gate_status, gate_claims, _gate_reason = evaluate_workers(
                    packet, baseline, worker_results
                )
            except (KeyError, TypeError, ValueError):
                raise ReportError("invalid verified worker contract") from None
            if (
                gate_status != "verified"
                or not validate_complete_packet_claims(packet, gate_claims)["valid"]
            ):
                raise ReportError("worker verification failed")

            def claim_map(items):
                return {
                    (c["evidence_id"], c["field"]): (type(c["value"]), c["value"])
                    for c in items
                }

            if claim_map(gate_claims) != claim_map(claims):
                raise ReportError("worker publication mismatch")
    elif roles != expected_roles:
        # Unsuccessful orchestration can have missing/mismatched workers.
        # Exact safe observations are retained, but mark the trace incomplete.
        trace_redacted = True
    safe_telemetry = {
        name: _number(telemetry.get(name), integer=name != "wall_seconds")
        for name in (
            "wall_seconds",
            "model_calls",
            "prompt_tokens",
            "completion_tokens",
        )
    }
    if safe_telemetry["model_calls"] is not None and safe_telemetry["model_calls"] > 6:
        raise ReportError("run exceeded call budget")
    quality, comparison = packet["evidence"][0], packet["evidence"][-1]
    if status != "verified":
        # Keep trusted quality issue types/counts, but never expose session
        # metrics, partial comparison rates or period windows on abstention.
        quality = {
            key: quality[key] for key in ("evidence_id", "kind", "valid", "issues")
        }
        comparison = {
            key: comparison[key] for key in ("evidence_id", "kind", "status", "reason")
        }
    if mode == "baseline":
        origin = "deterministic_reference"
    else:
        origin = result.get("published_claim_origin")
        if origin not in {
            None,
            "deterministic_quality_gate",
            "verified_tool_projection",
        }:
            raise ReportError("invalid claim origin")
    report = {
        "case_id": packet["case_id"],
        "mode": mode,
        "execution": execution,
        "source": "v2_frozen_synthetic",
        "status": status,
        "reason": reason,
        "periods": case["periods"] if status == "verified" else None,
        "claims": claims,
        "evidence": [quality, comparison],
        "workers": workers,
        "telemetry": safe_telemetry,
        "published_claim_origin": origin,
        "deterministic_gate_abstention": result.get("deterministic_gate_abstention")
        is True,
    }
    if trace_redacted:
        report["trace_redacted"] = True
    return report


def run_live(case_id: str, mode: str) -> dict[str, Any]:
    case = next(case for case in frozen_cases() if case["case_id"] == case_id)
    started = monotonic()
    if mode == "baseline":
        result = deterministic_baseline(case)
        telemetry = {"model_calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
    else:
        # No model/runtime import until explicit mode; frozen synthetic input.
        from clickstream.investigation.orchestration import run_case

        result = run_case(
            case,
            mode=mode,
            max_model_calls=6,
            timeout_seconds=45,
            evaluate_invalid=False,
        )
        telemetry = {
            name: result.get(name)
            for name in ("model_calls", "prompt_tokens", "completion_tokens")
        }
    telemetry["wall_seconds"] = monotonic() - started
    return build_public_report(
        case, mode, result, execution="local_live", telemetry=telemetry
    )


class InvestigationServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self, port: int = 8765, static_root: Path = STATIC, *, registry_path: Path | None = None
    ):
        if static_root.is_symlink() or static_root.parent.is_symlink():
            raise ValueError("unsafe web output")
        self.static_root = static_root.resolve(strict=True)
        if (
            not self.static_root.is_dir()
            or not (self.static_root / "index.html").is_file()
        ):
            raise ValueError("build web/dist first")
        self.registry: dict[str, dict] | None = None
        if registry_path is not None:
            from clickstream.investigation.registry import definition_contract, load_registry

            self.registry = {
                name: definition_contract(definition)
                for name, definition in load_registry(registry_path).items()
            }
        self.run_lock = Lock()
        super().__init__(("127.0.0.1", port), Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server: InvestigationServer

    def setup(self):
        super().setup()
        self.connection.settimeout(8)

    def log_message(self, _format, *_args):
        # No request bodies, raw URLs, host/origin strings or user values logged.
        return

    def _permitted(self) -> bool:
        hosts = self.headers.get_all("Host", [])
        port = self.server.server_port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if len(hosts) != 1 or hosts[0].lower() not in allowed:
            return False
        origins = self.headers.get_all("Origin", [])
        if origins and (
            len(origins) != 1 or origins[0] != f"http://{hosts[0].lower()}"
        ):
            return False
        fetch_sites = self.headers.get_all("Sec-Fetch-Site", [])
        return not fetch_sites or (
            len(fetch_sites) == 1 and fetch_sites[0] in {"none", "same-origin"}
        )

    def _respond(
        self, code: int, data: bytes, content_type: str, *, head: bool = False
    ) -> None:
        self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; connect-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.send_header("Connection", "close")
        self.end_headers()
        if not head:
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass

    def _json(self, code: int, payload: Any, *, head: bool = False) -> None:
        data = (
            json.dumps(payload, allow_nan=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        self._respond(code, data, "application/json; charset=utf-8", head=head)

    def _error(self, code: int, reason: str) -> None:
        self._json(code, {"error": reason}, head=getattr(self, "command", "") == "HEAD")

    def send_error(self, code, message=None, explain=None):
        self._error(code, "request_rejected")

    def _static(self, *, head: bool) -> None:
        # Reject encoded separators, dot segments, queries and arbitrary paths.
        if self.path in {"/", "/index.html"}:
            # Keep the existing local workbench URL. GitHub Pages serves the landing index directly.
            relative = "workbench.html" if (self.server.static_root / "workbench.html").is_file() else "index.html"
        elif self.path.startswith("/"):
            parts = self.path[1:].split("/")
            if not all(
                part not in {".", ".."} and SAFE_SEGMENT.fullmatch(part)
                for part in parts
            ):
                self._error(404, "not_found")
                return
            relative = "/".join(parts)
        else:
            self._error(404, "not_found")
            return
        try:
            candidate = (self.server.static_root / relative).resolve(strict=True)
            if (
                not candidate.is_relative_to(self.server.static_root)
                or candidate.suffix.lower() not in STATIC_SUFFIXES
                or not candidate.is_file()
            ):
                raise ValueError("static path")
            size = candidate.stat().st_size
            if size > MAX_STATIC_BYTES:
                raise ValueError("static size")
            with candidate.open("rb") as file:
                data = file.read(MAX_STATIC_BYTES + 1)
            if len(data) != size or len(data) > MAX_STATIC_BYTES:
                raise ValueError("static changed")
        except (OSError, RuntimeError, ValueError):
            self._error(404, "not_found")
            return
        mime = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        self._respond(200, data, mime, head=head)

    def _get(self, *, head: bool = False) -> None:
        if not self._permitted():
            self._error(403, "origin_or_host_rejected")
        elif self.path == "/api/scenarios":
            self._json(
                200,
                {
                    "scenarios": scenarios(),
                    "modes": list(MODES),
                    "default_mode": "baseline",
                    "local_available": True,
                },
                head=head,
            )
        elif self.path == "/api/registry" and self.server.registry is not None:
            self._json(
                200,
                {
                    "investigations": [self.server.registry[key] for key in sorted(self.server.registry)],
                    "local_available": True,
                },
                head=head,
            )
        elif self.path.startswith("/api/"):
            self._error(404, "not_found")
        else:
            self._static(head=head)

    def do_GET(self):
        self._get()

    def do_HEAD(self):
        self._get(head=True)

    def do_POST(self):
        if not self._permitted():
            self._error(403, "origin_or_host_rejected")
            return
        registered = self.path == "/api/registered-investigation"
        if self.path != "/api/run" and (not registered or self.server.registry is None):
            self._error(404, "not_found")
            return
        if self.headers.get_all("Transfer-Encoding"):
            self._error(400, "invalid_content_length")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,9}", lengths[0]):
            self._error(400, "invalid_content_length")
            return
        size = int(lengths[0])
        if size > MAX_BODY_BYTES:
            self._error(413, "body_too_large")
            return
        types = self.headers.get_all("Content-Type", [])
        if len(types) != 1 or types[0].lower().replace(" ", "") not in {
            "application/json",
            "application/json;charset=utf-8",
        }:
            self._error(415, "json_required")
            return
        try:
            raw = self.rfile.read(size)
            if not size or len(raw) != size:
                raise ValueError("incomplete body")
            payload = strict_json(raw)
            if registered:
                if not isinstance(payload, dict) or set(payload) != {"investigation_id"}:
                    raise ValueError("invalid payload")
                investigation_id = payload["investigation_id"]
                if not isinstance(investigation_id, str) or investigation_id not in self.server.registry:
                    raise ValueError("invalid selection")
            else:
                if not isinstance(payload, dict) or set(payload) != {"case_id", "mode"}:
                    raise ValueError("invalid payload")
                case_id, mode = payload["case_id"], payload["mode"]
                if (
                    not isinstance(case_id, str)
                    or case_id not in EXPECTED_STATUS
                    or not isinstance(mode, str)
                    or mode not in MODES
                ):
                    raise ValueError("invalid selection")
        except (ValueError, UnicodeError, OSError, RecursionError):
            self._error(400, "invalid_request")
            return
        if not self.server.run_lock.acquire(blocking=False):
            self._error(409, "run_in_progress")
            return
        try:
            if registered:
                # The optional MCP dependency is not loaded by the default UI.
                # Use the same fixed child process and parent validation as MCP.
                if __package__:
                    from .serve_investigation_mcp import AdapterError, run_registered
                else:
                    from serve_investigation_mcp import AdapterError, run_registered
                try:
                    report = run_registered(self.server.registry[investigation_id])
                except AdapterError as exc:
                    if str(exc) == "comparison_timeout":
                        self._error(504, "investigation_timeout")
                    else:
                        self._error(500, "investigation_failed")
                    return
            else:
                report = run_live(case_id, mode)
            # Worker errors remain structured abstentions, not successful facts.
            self._json(200, report)
        except Exception:
            self._error(500, "investigation_failed")
        finally:
            self.server.run_lock.release()

    def do_OPTIONS(self):
        self._error(405, "method_not_allowed")

    do_PUT = do_OPTIONS
    do_PATCH = do_OPTIONS
    do_DELETE = do_OPTIONS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--registry", type=Path, help="opt in to a fixed local investigation registry")
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("port must be 1024–65535")
    try:
        with InvestigationServer(args.port, registry_path=args.registry) as httpd:
            print(f"Investigation UI: http://127.0.0.1:{httpd.server_port}", flush=True)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass
    except (OSError, ValueError):
        print(
            "Could not start local UI; check web/dist, loopback port, and optional registry.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
