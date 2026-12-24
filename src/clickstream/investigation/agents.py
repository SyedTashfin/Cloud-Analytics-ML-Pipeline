"""Bounded, tool-only smolagents workers; no generated code execution.

V2 separates native tool collection from the final structured model decision.
smolagents 1.26 turns tool history into assistant/user prose; Ollama's small
model imitated that prose, failing to call the final tool in the V1 evaluation.
We now stop the real agent loop after actual required evidence reads, issue a
fresh structured selection request, and bind only explicitly selected observed
records. Values are tool projections, not LLM calculations.
"""

from __future__ import annotations

from copy import deepcopy
import json
from time import monotonic
from typing import Any

from smolagents import Model, OpenAIModel, Tool, ToolCallingAgent
from smolagents.memory import ActionStep
from smolagents.models import ChatMessage, ChatMessageToolCall, ChatMessageToolCallFunction, MessageRole
from smolagents.monitoring import LogLevel

MODEL_ID = "qwen2.5:3b-instruct"
ROLES = frozenset({"single", "analyst", "verification"})
MAX_ANSWER_BYTES = 4096
REASONS = {"evidence_ready", "quality_issue", "insufficient_evidence"}
READ_TOOLS = {"quality": "read_quality", "comparison": "compare_rates"}
ROLE_KINDS = {"single": ("quality", "comparison"), "analyst": ("comparison",), "verification": ("quality",)}
METRIC_FIELDS = (
    "status", "before.numerator", "before.denominator", "before.rate",
    "after.numerator", "after.denominator", "after.rate", "delta_pp",
    "within_pp", "mix_pp", "cohorts.0.delta_pp", "cohorts.1.delta_pp",
)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def _message(role: MessageRole, content: str) -> ChatMessage:
    # smolagents 1.26 expects text parts when it merges consecutive messages.
    return ChatMessage(role=role, content=[{"type": "text", "text": content}])


class EvidenceReader:
    """Role-scoped aggregate evidence and a bounded read log."""

    def __init__(self, packet: dict[str, Any], max_reads: int):
        self._records = tuple(deepcopy(packet["evidence"]))
        self.aliases = {f"E{i:02d}": record["evidence_id"] for i, record in enumerate(self._records, 1)}
        self._by_id = {eid: alias for alias, eid in self.aliases.items()}
        self.max_reads = max_reads
        self.read_ids: list[str] = []
        self.read_calls = 0
        self.tool_trace: list[dict[str, str]] = []
        self._observed: dict[str, dict[str, Any]] = {}

    def read(self, kind: str) -> str:
        if self.read_calls >= self.max_reads:
            raise ValueError("evidence read budget exhausted")
        self.read_calls += 1
        matches = [record for record in self._records if record.get("kind") == kind]
        if len(matches) != 1:
            raise ValueError("invalid or unavailable aggregate selector")
        record = deepcopy(matches[0])
        eid = record["evidence_id"]
        alias = self._by_id[eid]
        self.read_ids.append(eid)
        self._observed[alias] = record
        self.tool_trace.append({"tool": READ_TOOLS[kind], "alias": alias})
        record = deepcopy(record)
        record["evidence_id"] = alias
        return _json(record)

    def observed_aliases(self) -> dict[str, dict[str, Any]]:
        return deepcopy(self._observed)

    def observed_kinds(self) -> set[str]:
        return {record["kind"] for record in self._observed.values()}

    def decision_view(self) -> list[dict[str, Any]]:
        """Only gate statuses from actual observed records, no raw rows/IDs.

        Each alias denotes a declared canonical bundle: quality.valid; or
        comparison.status plus the fixed metric fields if verified.
        """
        return [
            {"evidence_id": alias, "kind": record["kind"], "valid": record["valid"], "issues": record["issues"]}
            if record["kind"] == "quality"
            else {"evidence_id": alias, "kind": record["kind"], "status": record["status"], "reason": record["reason"]}
            for alias, record in sorted(self._observed.items())
        ]


class CompareRates(Tool):
    name = "compare_rates"
    description = "Read precomputed conversion comparison: before/after rates, percentage-point change, cohort and mix decomposition."
    inputs = {}
    output_type = "string"

    def __init__(self, reader: EvidenceReader):
        self.reader = reader
        super().__init__()

    def forward(self) -> str:
        return self.reader.read("comparison")


class ReadQuality(Tool):
    name = "read_quality"
    description = "Read data-quality gate: distinct rows, validated fields/periods and quality issues."
    inputs = {}
    output_type = "string"

    def __init__(self, reader: EvidenceReader):
        self.reader = reader
        super().__init__()

    def forward(self) -> str:
        return self.reader.read("quality")


class LimitedModel(Model):
    """One common cap for collection and decision, including failed attempts."""

    def __init__(self, inner: Model, max_calls: int, reader: EvidenceReader, role: str):
        super().__init__(model_id=inner.model_id)
        self.inner = inner
        self.max_calls = max_calls
        self.reader = reader
        self.role = role
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.tokens_known = True

    def _invoke(self, messages, *, tools=None, response_format=None) -> ChatMessage:
        if self.calls >= self.max_calls:
            raise RuntimeError("model_call_budget_exhausted")
        self.calls += 1
        try:
            reply = self.inner.generate(messages, stop_sequences=None, response_format=response_format,
                                        tools_to_call_from=tools)
        except Exception:
            self.tokens_known = False
            raise
        usage = reply.token_usage
        if usage is None:
            self.tokens_known = False
        else:
            self.prompt_tokens += usage.input_tokens
            self.completion_tokens += usage.output_tokens
        return reply

    def generate(self, messages, stop_sequences=None, response_format=None, tools_to_call_from=None, **kwargs):
        """Native tool collection. Reserve one call for the later decision.

        Fresh concise read instruction avoids feeding the model flattened tool
        history. Only outstanding role-required tools are actually offered.
        """
        remaining = set(ROLE_KINDS[self.role]) - self.reader.observed_kinds()
        allowed = {READ_TOOLS[kind] for kind in remaining}
        if self.calls >= self.max_calls - 1 or not allowed:
            raise RuntimeError("read_stage_complete_or_budget_reserved")
        tools = [tool for tool in tools_to_call_from or [] if tool.name in allowed]
        if {tool.name for tool in tools} != allowed:
            raise RuntimeError("missing_required_read_tool")
        prompt = [
            _message(MessageRole.SYSTEM, "You are a read-only evidence worker. Call the offered evidence tools now. Do not write a final answer or generate code."),
            _message(MessageRole.USER, "Collect the outstanding aggregate evidence using: " + ", ".join(sorted(allowed))),
        ]
        reply = self._invoke(prompt, tools=tools)
        calls = reply.tool_calls or []
        names = [c.function.name for c in calls]
        # Do not reinterpret textual imitation as a native read. No final tool
        # or unrelated capability can execute, even if a model requests it.
        if not calls or not set(names).issubset(allowed) or len(names) != len(set(names)):
            raise ValueError("invalid_native_read_selection")
        return reply

    def parse_tool_calls(self, chat_message):
        raise ValueError("native_read_tool_required")

    def decide(self) -> ChatMessage:
        if set(ROLE_KINDS[self.role]) != self.reader.observed_kinds():
            raise RuntimeError("required_evidence_not_collected")
        system = (
            "You decide whether collected evidence is ready to publish. "
            "If quality.valid is false or comparison.reason is invalid_data, decision=abstain reason_code=quality_issue. "
            "Otherwise if comparison.status is abstained, decision=abstain reason_code=insufficient_evidence. "
            "Otherwise decision=ready reason_code=evidence_ready. "
            "Return only a JSON object with exactly three keys: decision (ready or abstain), "
            "evidence_ids (array of the exact evidence_id strings from every observed record), reason_code. "
            "Selecting an evidence ID selects its entire predefined evidence bundle. "
            "Do not generate numbers, omit IDs, invent IDs or write prose."
        )
        prompt = [_message(MessageRole.SYSTEM, system),
                  _message(MessageRole.USER, _json(self.reader.decision_view()))]
        return self._invoke(prompt, response_format={"type": "json_object"})


def local_model(model_id: str, seed: int = 17) -> Model:
    """Explicit loopback URL and synthetic key; no alternate provider or API auth."""
    if model_id != MODEL_ID:
        raise ValueError(f"only pre-verified local model {MODEL_ID} is supported")
    return OpenAIModel(model_id=model_id, api_base="http://127.0.0.1:11434/v1", api_key="ollama-local",
                       client_kwargs={"max_retries": 0, "timeout": 30.0}, retry=False,
                       temperature=0, seed=seed, max_tokens=512)


def worker_error(case_id: str, role: str, reason_code: str, elapsed: float = 0.0) -> dict[str, Any]:
    return {"case_id": case_id, "role": role, "status": "error", "reason_code": reason_code,
            "claims": [], "evidence_ids": [], "selected_evidence_ids": [], "raw_decision": None,
            "claim_origin": "tool_projected", "final_transport": None, "tool_trace": [],
            "model_calls": 0, "prompt_tokens": None, "completion_tokens": None,
            "elapsed_seconds": elapsed, "raw_output": None}


def _parse_answer(answer: str | None) -> tuple[dict[str, Any] | None, str]:
    if not isinstance(answer, str) or not answer or len(answer.encode("utf-8")) > MAX_ANSWER_BYTES:
        return None, "invalid_decision_content"
    try:
        def unique_object(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate key")
                result[key] = value
            return result
        obj = json.loads(answer, object_pairs_hook=unique_object,
                         parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
    except (ValueError, TypeError):
        return None, "invalid_decision_json"
    if not isinstance(obj, dict) or set(obj) != {"decision", "evidence_ids", "reason_code"}:
        return None, "invalid_decision_shape"
    decision, ids, reason = obj["decision"], obj["evidence_ids"], obj["reason_code"]
    if not isinstance(decision, str) or decision not in {"ready", "abstain"} or not isinstance(reason, str) or reason not in REASONS:
        return None, "invalid_decision_grammar"
    if not isinstance(ids, list) or not 1 <= len(ids) <= 2 or not all(isinstance(alias, str) and len(alias) <= 16 for alias in ids):
        return None, "invalid_selection_ids"
    if (decision == "ready") != (reason == "evidence_ready"):
        return obj, "inconsistent_decision_status"
    if len(set(ids)) != len(ids):
        return obj, "duplicate_selection"
    return obj, "ok"


def _project(decision: dict[str, Any], observed: dict[str, dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Copy evidence bundles actually selected; never invent omitted aliases.

    Ready selects all declared canonical facts in a verified record. Abstain
    selects only status evidence. No model-supplied numerical values exist.
    """
    claims = []
    selected = []
    for alias in dict.fromkeys(decision["evidence_ids"]):
        record = observed.get(alias)
        if record is None:
            continue
        eid = record["evidence_id"]
        selected.append(eid)
        if record["kind"] == "quality":
            fields = ("valid",)
        else:
            fields = METRIC_FIELDS if decision["decision"] == "ready" and record["status"] == "verified" else ("status",)
        for field in fields:
            value: Any = record
            for segment in field.split("."):
                value = value[int(segment)] if isinstance(value, list) else value[segment]
            claims.append({"evidence_id": eid, "field": field, "value": value})
    return claims, selected


def execute_worker(packet: dict[str, Any], role: str, model: Model, max_model_calls: int) -> dict[str, Any]:
    """Actual smolagents tool loop, followed by one bounded structured decision."""
    start = monotonic()
    if role not in ROLES or not 2 <= max_model_calls <= 12:
        return worker_error(packet.get("case_id", "unknown"), role, "invalid_worker_configuration")
    reader = EvidenceReader(packet, max_reads=len(ROLE_KINDS[role]))
    tools: list[Tool] = []
    if role in {"single", "analyst"}:
        tools.append(CompareRates(reader))
    if role in {"single", "verification"}:
        tools.append(ReadQuality(reader))
    capped = LimitedModel(model, max_model_calls, reader, role)
    runtime = ToolCallingAgent(tools=tools, model=capped, max_steps=max_model_calls - 1,
                               add_base_tools=False, verbosity_level=LogLevel.OFF,
                               max_tool_threads=1, name=role)
    reason = "incomplete_evidence_collection"
    status = "error"
    decision = None
    claims: list[dict[str, Any]] = []
    selected: list[str] = []
    raw_output = None
    final_transport = None
    stream = runtime.run(packet["question"], stream=True)
    try:
        read_complete = False
        for step in stream:
            # Stop at a finalized real read step. Never let smolagents invoke
            # automatic final prose generation or synthesize a final tool call.
            if isinstance(step, ActionStep) and step.error is None and set(ROLE_KINDS[role]) == reader.observed_kinds():
                read_complete = True
                break
        if read_complete:
            reply = capped.decide()
            final_transport = "structured_text"
            if reply.tool_calls:
                reason = "unexpected_decision_tool_call"
            else:
                decision, reason = _parse_answer(reply.content)
                if decision is not None:
                    raw_output = reply.content  # exact bounded model JSON, not rewritten prose
                    claims, selected = _project(decision, reader.observed_aliases())
                    if reason == "ok":
                        if set(decision["evidence_ids"]) != set(reader.observed_aliases()):
                            reason = "incomplete_or_unobserved_selection"
                        else:
                            status = "ok" if decision["decision"] == "ready" else "abstain"
                            reason = decision["reason_code"]
    except Exception:
        reason = "worker_execution_failed"
    finally:
        stream.close()
    return {"case_id": packet["case_id"], "role": role, "status": status, "reason_code": reason,
            "claims": claims, "evidence_ids": sorted(set(reader.read_ids)), "selected_evidence_ids": sorted(selected),
            "raw_decision": decision, "claim_origin": "tool_projected", "final_transport": final_transport,
            "tool_trace": reader.tool_trace, "model_calls": capped.calls,
            "prompt_tokens": capped.prompt_tokens if capped.tokens_known else None,
            "completion_tokens": capped.completion_tokens if capped.tokens_known else None,
            "elapsed_seconds": monotonic() - start, "raw_output": raw_output}


class ScriptedModel(Model):
    """Offline integration fixture, explicitly NOT a model accuracy baseline."""

    def __init__(self, role: str):
        super().__init__(model_id="scripted-test")
        self.role = role
        self.step = 0

    def generate(self, messages, stop_sequences=None, response_format=None, tools_to_call_from=None, **kwargs):
        self.step += 1
        if tools_to_call_from:
            tool = sorted(tools_to_call_from, key=lambda tool: tool.name)[0]
            return ChatMessage(role=MessageRole.ASSISTANT, tool_calls=[ChatMessageToolCall(
                function=ChatMessageToolCallFunction(name=tool.name, arguments={}), id=f"test-{self.step}", type="function")])
        # Read only actual observed status records provided to the model's fresh
        # decision request. Scripted mode exercises transport, not model quality.
        content = messages[-1].content
        records = json.loads(content[0]["text"])
        quality_invalid = any(record.get("valid") is False or record.get("reason") == "invalid_data" for record in records)
        insufficient = any(record.get("status") == "abstained" for record in records)
        reason = "quality_issue" if quality_invalid else "insufficient_evidence" if insufficient else "evidence_ready"
        return ChatMessage(role=MessageRole.ASSISTANT, content=_json({
            "decision": "ready" if reason == "evidence_ready" else "abstain",
            "evidence_ids": [record["evidence_id"] for record in records], "reason_code": reason,
        }))
