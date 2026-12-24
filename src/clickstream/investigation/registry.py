"""Strict, operator-authored registry of bounded investigation definitions.

Registry inputs are data, never instructions, source paths or executable queries.
Only immutable definition content (not a display title) is used for evidence IDs.
"""

from __future__ import annotations

from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

MAX_REGISTRY_BYTES = 32 * 1024
MAX_INVESTIGATIONS = 16
METRIC = "session_conversion_daypart_v1"
ID_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,47}", re.ASCII)
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
FIXTURE_IDS = frozenset(f"v2-{i:02}" for i in range(1, 13))


class RegistryError(ValueError):
    """Fixed reason code; never embeds file paths, input values or OS errors."""


def canonical_bytes(obj: Any) -> bytes:
    """Stable compact UTF-8 JSON, rejecting NaN and non-JSON values."""
    try:
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                          allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, OverflowError, RecursionError):
        raise RegistryError("invalid_canonical_json") from None


def canonical_sha256(obj: Any) -> str:
    return hashlib.sha256(canonical_bytes(obj)).hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise RegistryError("duplicate_json_key")
        out[key] = value
    return out


def _reject_constant(_value: str) -> None:
    raise RegistryError("invalid_json_constant")


def _parse_date(value: object) -> date:
    if not isinstance(value, str) or not DATE_PATTERN.fullmatch(value):
        raise RegistryError("invalid_period_date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise RegistryError("invalid_period_date") from None


def _periods(value: object) -> dict[str, list[str]]:
    if not isinstance(value, dict) or set(value) != {"before", "after"}:
        raise RegistryError("invalid_periods")
    parsed: dict[str, tuple[date, date]] = {}
    for name in ("before", "after"):
        window = value[name]
        if not isinstance(window, list) or len(window) != 2:
            raise RegistryError("invalid_periods")
        start, end = map(_parse_date, window)
        if not 0 <= (end - start).days <= 30:
            raise RegistryError("invalid_period_length")
        parsed[name] = (start, end)
    if parsed["before"][1] >= parsed["after"][0]:
        raise RegistryError("invalid_period_order")
    return {name: [d.isoformat() for d in parsed[name]] for name in ("before", "after")}


def _normalize_entry(entry: object) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise RegistryError("invalid_investigation")
    source = entry.get("source")
    if source == "synthetic":
        required = {"id", "metric", "source", "fixture_id"}
    elif source == "local_session_features":
        required = {"id", "metric", "source", "periods"}
    else:
        raise RegistryError("invalid_source")
    if set(entry) not in (required, required | {"title"}):
        raise RegistryError("invalid_investigation_keys")
    investigation_id = entry["id"]
    if not isinstance(investigation_id, str) or not ID_PATTERN.fullmatch(investigation_id):
        raise RegistryError("invalid_investigation_id")
    if entry["metric"] != METRIC:
        raise RegistryError("invalid_metric")
    normalized = {"id": investigation_id, "metric": METRIC, "source": source}
    if "title" in entry:
        title = entry["title"]
        if not isinstance(title, str) or not (1 <= len(title) <= 80) or not title.isprintable() or not title.strip():
            raise RegistryError("invalid_title")
        normalized["title"] = title
    if source == "synthetic":
        fixture = entry["fixture_id"]
        if not isinstance(fixture, str) or fixture not in FIXTURE_IDS:
            raise RegistryError("invalid_fixture_id")
        normalized["fixture_id"] = fixture
    else:
        normalized["periods"] = _periods(entry["periods"])
    return normalized


def definition_contract(entry: dict) -> dict:
    """Return a validated defensive copy, excluding the display-only title."""
    normalized = _normalize_entry(entry)
    normalized.pop("title", None)
    return normalized


def load_registry(path: Path | str) -> dict[str, dict]:
    """Load a bounded, ordinary operator file without following its final symlink.

    File descriptor checks avoid checking one pathname then reading another file.
    O_NONBLOCK prevents waiting on a named pipe before the regular-file check.
    """
    try:
        if not hasattr(os, "O_NOFOLLOW"):
            raise RegistryError("registry_file_unsupported")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise RegistryError("registry_file_not_regular")
            if info.st_size > MAX_REGISTRY_BYTES:
                raise RegistryError("registry_file_too_large")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                data = handle.read(MAX_REGISTRY_BYTES + 1)
            if len(data) > MAX_REGISTRY_BYTES:
                raise RegistryError("registry_file_too_large")
        finally:
            os.close(fd)
    except RegistryError:
        raise
    except (OSError, TypeError, ValueError):
        raise RegistryError("registry_file_unavailable") from None
    try:
        root = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=_reject_constant)
    except RegistryError:
        raise
    except (UnicodeError, ValueError, RecursionError):
        raise RegistryError("invalid_registry_json") from None
    if not isinstance(root, dict) or set(root) != {"registry_version", "investigations"}:
        raise RegistryError("invalid_registry_keys")
    if type(root["registry_version"]) is not int or root["registry_version"] != 1:
        raise RegistryError("unsupported_registry_version")
    entries = root["investigations"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_INVESTIGATIONS:
        raise RegistryError("invalid_investigation_count")
    result: dict[str, dict] = {}
    for raw in entries:
        normalized = _normalize_entry(raw)
        investigation_id = normalized["id"]
        if investigation_id in result:
            raise RegistryError("duplicate_investigation_id")
        result[investigation_id] = normalized
    return result
