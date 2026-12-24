"""Independent frozen/hostile input and native consumer integration checks."""
from copy import deepcopy
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import re
import stat
import subprocess
import sys

import pytest

from clickstream.investigation.handoff import (
    HandoffError, create_handoff, parse_intent, verify_handoff,
)
from clickstream.investigation.registry import canonical_sha256

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "reports" / "evidence-packs" / "synthetic"
SMOKE = ROOT / "reports" / "investigation" / "mcp-model-smoke-2026-12-24" / "raw.json"
CLI = ROOT / "scripts" / "agent_handoff.py"
CANARY = "NEVER-EXPORT-PRIVATE-SOURCE-SENTINEL"


def frozen(case="conversion-decline"):
    return json.loads((FROZEN / f"{case}.json").read_bytes())


def intent_obj(pack, view="executive", columns=()):
    evidence = pack["result"]["evidence"][1]["evidence_id"]
    return {"intent_version": 1, "pack_sha256": pack["pack_sha256"],
            "view": view, "optional_claims": [
                {"evidence_id": evidence, "field": f"cohorts.{col}.delta_pp"}
                for col in columns]}


def encode(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode()


def render(pack, **kwargs):
    return create_handoff(pack, expected_definition=pack["definition"], **kwargs)


def roundtrip(pack, report, receipt, **kwargs):
    verify_handoff(pack, report, receipt, expected_definition=pack["definition"], **kwargs)


def independently_expected(pack):
    comparison = pack["result"]["evidence"][1]
    result = {}
    for period in ("before", "after"):
        counts = [(c[period]["numerator"], c[period]["denominator"])
                  for c in comparison["cohorts"]]
        converted = sum(x[0] for x in counts)
        sessions = sum(x[1] for x in counts)
        result[period] = (converted, sessions, Fraction(converted, sessions),
                          [Fraction(*x) for x in counts],
                          [Fraction(x[1], sessions) for x in counts])
    br, ar = result["before"][3], result["after"][3]
    bw, aw = result["before"][4], result["after"][4]
    within = sum((a+b)*(r-s)/2 for a, b, r, s in zip(aw, bw, ar, br))
    mix = sum((a-b)*(r+s)/2 for a, b, r, s in zip(aw, bw, ar, br))
    delta = result["after"][2] - result["before"][2]
    assert within + mix == delta
    return result, delta, within, mix


def core_facts(pack, report):
    values, delta, within, mix = independently_expected(pack)
    text = report.decode()
    for period, (converted, sessions, rate, *_) in values.items():
        assert f"{converted}/{sessions}" in text
        assert f"{float(rate * 100):.2f}%" in text
        for day in pack["result"]["periods"][period]:
            assert day in text
    for component in (delta, within, mix):
        number = 0.0 if round(float(component*100), 2) == 0 else float(component*100)
        assert f"{number:+.2f}" in text
    assert "not a causal" in text.lower()
    assert pack["pack_sha256"] in text


@pytest.mark.parametrize("case", ["conversion-decline", "stable-conversion"])
@pytest.mark.parametrize("view", ["executive", "analyst"])
@pytest.mark.parametrize("columns", [(), (0,), (1, 0)])
def test_valid_intents_preserve_independent_mandatory_facts(case, view, columns):
    pack = frozen(case)
    raw = encode(intent_obj(pack, view, columns))
    assert parse_intent(raw) == json.loads(raw)
    report, receipt = render(pack, view=view, intent=raw)
    assert receipt["status"] == "verified"
    assert receipt["accepted_claims"] == json.loads(raw)["optional_claims"]
    core_facts(pack, report)
    roundtrip(pack, report, receipt)


def invalid_intent(pack, variant):
    obj = intent_obj(pack, columns=(0,))
    if variant == "duplicate-key":
        return b'{"intent_version":1,"intent_version":1}'
    if variant == "nested-duplicate":
        return encode(obj).replace(b'"field":', b'"field":"cohorts.0.delta_pp","field":')
    if variant == "unknown-key":
        obj["text"] = CANARY
    elif variant == "numeric-value":
        obj["optional_claims"][0]["value"] = 99
    elif variant == "wrong-version":
        obj["intent_version"] = 2
    elif variant == "boolean-version":
        obj["intent_version"] = True
    elif variant == "wrong-digest":
        obj["pack_sha256"] = "0"*64
    elif variant == "wrong-view":
        obj["view"] = "analyst"
    elif variant == "unsupported-view":
        obj["view"] = CANARY
    elif variant == "duplicate-claim":
        obj["optional_claims"] *= 2
    elif variant == "too-many-claims":
        obj["optional_claims"] *= 7
    elif variant == "unknown-field":
        obj["optional_claims"][0]["field"] = "cohorts.2.delta_pp"
    elif variant == "mandatory-instead-of-optional":
        obj["optional_claims"][0]["field"] = "before.numerator"
    elif variant == "foreign-comparison":
        obj["optional_claims"][0]["evidence_id"] = frozen("duplicate-session")["result"]["evidence"][1]["evidence_id"]
    elif variant == "quality-instead-of-comparison":
        obj["optional_claims"][0]["evidence_id"] = pack["result"]["evidence"][0]["evidence_id"]
    elif variant == "markup":
        obj["optional_claims"][0]["field"] = f"<script>{CANARY}</script>"
    elif variant == "arbitrary-claim-string":
        obj["optional_claims"] = [CANARY]
    elif variant == "array-root":
        return b"[]"
    elif variant == "invalid-utf8":
        return b"\xff"
    elif variant == "nan":
        return encode(obj).replace(b'"intent_version":1', b'"intent_version":NaN')
    elif variant == "oversized":
        return b" " * 4097
    elif variant == "deeply-nested":
        return b"[" * 1500 + b"0" + b"]" * 1500
    elif variant == "invalid-json":
        return b"{"
    return encode(obj)


@pytest.mark.parametrize("variant", [
    "duplicate-key", "nested-duplicate", "unknown-key", "numeric-value",
    "wrong-version", "boolean-version", "wrong-digest", "wrong-view",
    "unsupported-view", "duplicate-claim", "too-many-claims", "unknown-field",
    "mandatory-instead-of-optional", "foreign-comparison",
    "quality-instead-of-comparison", "markup", "arbitrary-claim-string",
    "array-root", "invalid-utf8", "nan", "oversized", "deeply-nested", "invalid-json",
])
def test_bad_intent_cannot_publish_unsupported_content(variant):
    pack = frozen()
    report, receipt = render(pack, intent=invalid_intent(pack, variant))
    assert receipt["status"] == "fallback"
    assert not receipt["accepted_claims"]
    core_facts(pack, report)
    assert CANARY.encode() not in report
    assert CANARY not in json.dumps(receipt)
    roundtrip(pack, report, receipt)


def test_native_smoke_hallucination_is_never_published():
    pack = frozen("duplicate-session")
    smoke_case = next(c for c in json.loads(SMOKE.read_bytes())["cases"]
                      if c["case_id"] == "duplicate-session")
    raw = smoke_case["final_response"].encode()
    fabricated = json.loads(raw)
    assert fabricated["before_numerator"] == 50 and fabricated["after_numerator"] == 49
    report, receipt = render(pack, intent=raw)
    assert receipt["status"] == "abstained" and receipt["model_calls"] == 0
    assert "invalid_data" in report.decode()
    assert not re.search(r"\b\d+(?:\.\d+)?%|\b\d+/\d+", report.decode())
    roundtrip(pack, report, receipt)


def rehash(pack):
    pack["pack_sha256"] = canonical_sha256({k: v for k, v in pack.items() if k != "pack_sha256"})


@pytest.mark.parametrize("variant", ["digest", "rehashed-arithmetic", "wrong-window",
                                     "wrong-id", "wrong-source", "wrong-metric",
                                     "wrong-expected-digest"])
def test_untrusted_or_misbound_pack_is_fatal_not_fallback(variant):
    pack = frozen()
    expected = deepcopy(pack["definition"])
    kwargs = {}
    if variant == "digest":
        pack["pack_sha256"] = "0"*64
    elif variant == "rehashed-arithmetic":
        pack["result"]["evidence"][1]["delta_pp"] = 77.0
        rehash(pack)
    elif variant == "wrong-window":
        pack["result"]["periods"]["before"] = ["2026-04-19", "2026-04-24"]
        rehash(pack)
    elif variant == "wrong-id":
        expected["id"] = "different-approved-id"
    elif variant == "wrong-source":
        expected = {"id": expected["id"], "metric": expected["metric"],
                    "source": "local_session_features",
                    "periods": deepcopy(pack["result"]["periods"])}
    elif variant == "wrong-metric":
        expected["metric"] = "other_metric"
    elif variant == "wrong-expected-digest":
        kwargs["expected_sha256"] = "0"*64
    with pytest.raises(HandoffError):
        create_handoff(pack, expected_definition=expected, **kwargs)


def test_self_rehashed_consistent_pack_needs_external_digest_for_identity():
    original = frozen()
    pack = deepcopy(original)
    pack["snapshot"]["selected_input_sha256"] = "a"*64
    rehash(pack)
    report, receipt = render(pack)
    assert receipt["verification_grade"] == "offline"
    assert "authenticity" in report.decode().lower()
    roundtrip(pack, report, receipt)
    with pytest.raises(HandoffError):
        render(pack, expected_sha256=original["pack_sha256"])
    with pytest.raises(HandoffError):
        roundtrip(pack, report, receipt, expected_sha256=original["pack_sha256"])


def test_operator_display_title_is_never_a_publication_instruction():
    pack = frozen()
    expected = {**pack["definition"], "title": CANARY}
    report, receipt = create_handoff(pack, expected_definition=expected)
    assert CANARY.encode() not in report
    assert CANARY not in json.dumps(receipt)
    verify_handoff(pack, report, receipt, expected_definition=expected)


@pytest.mark.parametrize("variant", ["report-bytes", "receipt-status", "receipt-extra",
                                     "receipt-report-hash", "receipt-pack-hash"])
def test_offline_receipt_rejects_tampered_output(variant):
    pack = frozen()
    report, receipt = render(pack)
    roundtrip(pack, report, receipt)
    if variant == "report-bytes":
        report += b"\nInvented 99.9% conversion.\n"
    elif variant == "receipt-status":
        receipt["status"] = "abstained"
    elif variant == "receipt-extra":
        receipt["unrecognized"] = CANARY
    elif variant == "receipt-report-hash":
        receipt["report_sha256"] = "0"*64
    elif variant == "receipt-pack-hash":
        receipt["pack_sha256"] = "0"*64
    with pytest.raises(HandoffError):
        roundtrip(pack, report, receipt)


@pytest.mark.parametrize("reason", ["model_timeout", "model_failed"])
def test_failed_model_call_uses_exact_baseline_facts(reason):
    pack = frozen()
    report, receipt = render(pack, model_called=True, fallback_reason=reason)
    assert receipt["status"] == "fallback" and receipt["reason"] == reason
    assert receipt["model_calls"] == 1
    core_facts(pack, report)
    roundtrip(pack, report, receipt)


def test_model_never_called_on_abstention_replay():
    pack = frozen("duplicate-session")
    report, receipt = render(pack, intent=b'{"claims": [999]}')
    assert receipt["status"] == "abstained" and receipt["model_calls"] == 0
    assert not re.search(r"\b\d+(?:\.\d+)?%", report.decode())
    roundtrip(pack, report, receipt)


@pytest.mark.parametrize("variant", ["duplicate-key", "nested-duplicate", "invalid-utf8",
                                     "nan", "oversized", "deeply-nested", "invalid-json"])
def test_strict_json_parser_rejects_ambiguous_malformed_payloads(variant):
    with pytest.raises(HandoffError):
        parse_intent(invalid_intent(frozen(), variant))


def test_self_rehashed_receipt_and_fabricated_report_are_not_accepted():
    pack = frozen()
    report, receipt = render(pack)
    report += b"\nConversion is 99.9%.\n"
    receipt["report_sha256"] = hashlib.sha256(report).hexdigest()
    receipt["receipt_sha256"] = canonical_sha256(
        {k: v for k, v in receipt.items() if k != "receipt_sha256"})
    with pytest.raises(HandoffError):
        roundtrip(pack, report, receipt)


def run_cli(*args, cwd):
    return subprocess.run([sys.executable, str(CLI), *map(str, args)], cwd=cwd,
                          capture_output=True, timeout=100, check=False)


@pytest.mark.parametrize("case,expected", [("conversion-decline", "verified"),
                                           ("duplicate-session", "abstained")])
def test_real_mcp_cli_private_run_and_verification(tmp_path, case, expected):
    pytest.importorskip("mcp")
    pack = frozen(case)
    registry = tmp_path / "registry.json"
    registry.write_bytes(encode({"registry_version": 1,
                                 "investigations": [{**pack["definition"], "title": CANARY}]}))
    output = tmp_path / "private-report"
    run = run_cli("run", "--registry", registry, "--investigation", case,
                  "--output", output, cwd=tmp_path)
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert set(x.name for x in output.iterdir()) == {"pack.json", "receipt.json", "report.md"}
    assert stat.S_IMODE(output.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(x.stat().st_mode) == 0o600 for x in output.iterdir())
    live_pack = json.loads((output / "pack.json").read_bytes())
    assert live_pack == pack
    report = (output / "report.md").read_bytes()
    receipt = json.loads((output / "receipt.json").read_bytes())
    assert receipt["status"] == expected
    assert CANARY.encode() not in report + run.stdout + run.stderr
    assert str(tmp_path).encode() not in report + run.stdout + run.stderr
    roundtrip(pack, report, receipt)
    checked = run_cli("verify", "--registry", registry, "--investigation", case,
                      "--directory", output, cwd=tmp_path)
    assert checked.returncode == 0, (checked.stdout, checked.stderr)
    before = {x.name: hashlib.sha256(x.read_bytes()).hexdigest() for x in output.iterdir()}
    rejected = run_cli("run", "--registry", registry, "--investigation", case,
                       "--output", output, cwd=tmp_path)
    assert rejected.returncode != 0
    assert before == {x.name: hashlib.sha256(x.read_bytes()).hexdigest() for x in output.iterdir()}


@pytest.mark.parametrize("reason", ["unknown-investigation", "output-symlink", "intent-symlink"])
def test_cli_refuses_bad_invocation_without_writing_or_leaking(tmp_path, reason):
    pytest.importorskip("mcp")
    pack = frozen()
    registry = tmp_path / "registry.json"
    registry.write_bytes(encode({"registry_version": 1, "investigations": [pack["definition"]]}))
    output = tmp_path / "output"
    args = ["run", "--registry", registry, "--investigation", pack["definition"]["id"],
            "--output", output]
    if reason == "unknown-investigation":
        args[args.index("--investigation")+1] = "unknown-approved-id"
    elif reason == "output-symlink":
        real = tmp_path / "unrelated"
        real.mkdir()
        (real / "secret").write_text(CANARY)
        output.symlink_to(real, target_is_directory=True)
    else:
        real = tmp_path / "private-intent"
        real.write_text(CANARY)
        link = tmp_path / "intent.json"
        link.symlink_to(real)
        args.extend(["--intent-file", link])
    run = run_cli(*args, cwd=tmp_path)
    assert run.returncode != 0
    assert CANARY.encode() not in run.stdout + run.stderr
    assert str(tmp_path).encode() not in run.stdout + run.stderr
    if reason == "output-symlink":
        assert list(real.iterdir()) == [real / "secret"]
    else:
        assert not output.exists()


def cli_module(monkeypatch):
    """Import the production CLI without running its main block."""
    import importlib.util
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("handoff_acceptance_cli", CLI)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def registry_for(tmp_path, case="conversion-decline"):
    pack = frozen(case)
    registry = tmp_path / "registry.json"
    registry.write_bytes(encode({"registry_version": 1, "investigations": [pack["definition"]]}))
    return pack, registry


def test_withheld_cli_local_model_flag_never_calls_model(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    cli = cli_module(monkeypatch)
    pack, registry = registry_for(tmp_path, "duplicate-session")
    calls = []

    def forbidden(*args):
        calls.append(args)
        raise AssertionError("withheld evidence must bypass model")

    monkeypatch.setattr(cli, "local_model", forbidden)
    output = tmp_path / "output"
    status = cli.main(["run", "--registry", str(registry), "--investigation",
                       pack["definition"]["id"], "--output", str(output), "--local-model"])
    assert status == 0 and not calls
    receipt = json.loads((output / "receipt.json").read_bytes())
    assert receipt["status"] == "abstained" and receipt["model_calls"] == 0


@pytest.mark.parametrize("failure", [TimeoutError, KeyboardInterrupt])
def test_transport_failure_or_cancellation_produces_no_report(tmp_path, monkeypatch, failure):
    cli = cli_module(monkeypatch)
    pack, registry = registry_for(tmp_path)

    async def interrupted(*args):
        raise failure(CANARY)

    monkeypatch.setattr(cli, "fetch_pack", interrupted)
    output = tmp_path / "output"
    status = cli.main(["run", "--registry", str(registry), "--investigation",
                       pack["definition"]["id"], "--output", str(output)])
    assert status != 0
    assert not output.exists() and not list(tmp_path.glob(".handoff-stage-*"))


def test_stage_cancellation_cleans_partial_files(tmp_path, monkeypatch):
    cli = cli_module(monkeypatch)
    pack = frozen()
    report, receipt = render(pack)
    export = cli.export_pack

    def stop_after_first_file(path, data):
        if path.name == "report.md":
            raise KeyboardInterrupt
        export(path, data)

    monkeypatch.setattr(cli, "export_pack", stop_after_first_file)
    output = tmp_path / "output"
    with pytest.raises(KeyboardInterrupt):
        cli.publish(output, pack, report, receipt)
    assert not output.exists() and not list(tmp_path.glob(".handoff-stage-*"))


def test_cli_externally_expected_digest_rejection_has_no_output(tmp_path):
    pytest.importorskip("mcp")
    pack, registry = registry_for(tmp_path)
    output = tmp_path / "output"
    run = run_cli("run", "--registry", registry, "--investigation", pack["definition"]["id"],
                  "--output", output, "--expected-sha256", "0"*64, cwd=tmp_path)
    assert run.returncode != 0 and not output.exists()
    assert not list(tmp_path.glob(".handoff-stage-*"))


def test_cli_nested_symlink_parent_cannot_escape_operator_directory(tmp_path):
    pytest.importorskip("mcp")
    pack, registry = registry_for(tmp_path)
    external = tmp_path / "unrelated"
    external.mkdir()
    (external / "nested").mkdir()
    link = tmp_path / "linked"
    link.symlink_to(external, target_is_directory=True)
    output = link / "nested" / "output"
    run = run_cli("run", "--registry", registry, "--investigation", pack["definition"]["id"],
                  "--output", output, cwd=tmp_path)
    assert run.returncode != 0 and not output.exists()
    assert not list((external / "nested").iterdir())


def test_publication_uncertainty_leaves_complete_verifiable_bundle(tmp_path, monkeypatch):
    import os
    cli = cli_module(monkeypatch)
    pack = frozen()
    report, receipt = render(pack)
    fsync = os.fsync

    def fail_directory_sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("simulated directory fsync uncertainty")
        fsync(fd)

    monkeypatch.setattr(cli.os, "fsync", fail_directory_sync)
    output = tmp_path / "output"
    with pytest.raises(HandoffError, match="publication_uncertain"):
        cli.publish(output, pack, report, receipt)
    assert set(x.name for x in output.iterdir()) == {"pack.json", "receipt.json", "report.md"}
    assert not list(tmp_path.glob(".handoff-stage-*"))
    roundtrip(json.loads((output / "pack.json").read_bytes()),
              (output / "report.md").read_bytes(),
              json.loads((output / "receipt.json").read_bytes()))


@pytest.mark.parametrize("case,kind", [
    ("conversion-decline", "verified"), ("conversion-decline", "fallback"),
    ("duplicate-session", "abstained"),
])
def test_published_json_schemas_match_runtime_receipts(case, kind):
    jsonschema = pytest.importorskip("jsonschema")
    pack = frozen(case)
    intent = intent_obj(pack, columns=() if kind == "abstained" else (0,))
    schema = json.loads((ROOT / "schemas" / "agent-handoff-intent-v1.json").read_bytes())
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(intent, schema)
    raw = encode(intent) if kind != "fallback" else b'{"bad":1}'
    report, receipt = render(pack, intent=raw)
    assert receipt["status"] == kind
    schema = json.loads((ROOT / "schemas" / "agent-handoff-receipt-v1.json").read_bytes())
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(receipt, schema)
    roundtrip(pack, report, receipt)


@pytest.mark.parametrize("status", [200, 302])
def test_optional_model_worker_fixed_loopback_only_and_no_redirect(monkeypatch, status):
    import http.client
    import io
    cli = cli_module(monkeypatch)
    raw = encode(intent_obj(frozen(), columns=(0,)))
    events = []
    output = io.BytesIO()

    class Response:
        def read(self, limit):
            assert limit == 32769
            return encode({"message": {"content": raw.decode()}})

    class FixedConnection:
        def __init__(self, host, port, timeout):
            events.append(("connect", host, port, timeout))

        def request(self, method, path, body, headers):
            request = json.loads(body)
            assert request["model"] == "qwen2.5:3b-instruct"
            assert request["stream"] is False
            assert request["messages"][1]["content"] == raw.decode()
            assert headers == {"Content-Type": "application/json"}
            events.append(("request", method, path))

        def getresponse(self):
            response = Response()
            response.status = status
            return response

        def close(self):
            events.append(("close",))

    monkeypatch.setattr(http.client, "HTTPConnection", FixedConnection)
    monkeypatch.setattr(cli.sys, "stdin", type("In", (), {"buffer": io.BytesIO(raw)})())
    monkeypatch.setattr(cli.sys, "stdout", type("Out", (), {"buffer": output})())
    result = cli.local_plan_worker()
    assert events == [("connect", "127.0.0.1", 11434, 12), ("request", "POST", "/api/chat"), ("close",)]
    assert result == (0 if status == 200 else 2)
    assert output.getvalue() == (raw if status == 200 else b"")


@pytest.mark.parametrize("failure", [subprocess.TimeoutExpired, KeyboardInterrupt])
def test_model_subprocess_cleanup_and_claim_only_prompt(monkeypatch, failure):
    cli = cli_module(monkeypatch)
    pack = frozen()
    events = []

    class Child:
        returncode = -9

        def __init__(self, args, **kwargs):
            assert args == [sys.executable, str(CLI.resolve()), "_local-plan"]
            assert kwargs["stdin"] == subprocess.PIPE and kwargs["stdout"] == subprocess.PIPE

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            events.append("exit")

        def communicate(self, input, timeout):
            assert timeout == 15
            prompt = json.loads(input)
            assert prompt == intent_obj(pack, columns=(0, 1))
            if failure is subprocess.TimeoutExpired:
                raise failure("local worker", timeout)
            raise failure()

        def kill(self):
            events.append("kill")

        def wait(self):
            events.append("wait")

    monkeypatch.setattr(cli.subprocess, "Popen", Child)
    if failure is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt):
            cli.local_model(pack, "executive")
    else:
        assert cli.local_model(pack, "executive") == (None, "model_timeout")
    assert events == ["kill", "wait", "exit"]
