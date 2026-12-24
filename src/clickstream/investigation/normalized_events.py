"""Bounded local import for explicitly sessionized UTC event streams.

No event ID is supplied, so identical triples are retained as separate events.
Session keys must be globally unique per source session, not recycled across
days. Session start (minimum UTC timestamp) determines date and hour. The
purchase count counts event occurrences, not orders or revenue. The caller is
responsible for providing complete sessions, including later-day events.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import stat
from datetime import datetime
from pathlib import Path
from typing import Any

_HEADER = ["session_id", "event_timestamp_utc", "event_name"]
_SESSION = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z")
_CODES = frozenset({
    "invalid_limits", "input_unavailable", "input_not_regular", "input_changed",
    "input_too_large", "invalid_utf8", "invalid_header", "invalid_row",
    "invalid_session_id", "invalid_timestamp", "invalid_event_name",
    "too_many_events", "too_many_sessions", "no_events",
})


class NormalizedInputError(ValueError):
    """Fixed diagnostic codes; never includes source values or a path."""

    def __init__(self, code: str):
        self.code = code if code in _CODES else "invalid_row"
        super().__init__(self.code)


def _identity(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev, info.st_ino, info.st_mode, info.st_size,
        info.st_mtime_ns, info.st_ctime_ns,
    )


def _read_bounded(path: str | os.PathLike[str], max_bytes: int) -> bytes:
    try:
        # lstat rejects the final symlink and nonregular objects before open.
        original = os.lstat(path)
        if not stat.S_ISREG(original.st_mode):
            raise NormalizedInputError("input_not_regular")
        if original.st_size > max_bytes:
            raise NormalizedInputError("input_too_large")
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
        fd = os.open(path, flags)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):
                raise NormalizedInputError("input_not_regular")
            if _identity(original) != _identity(before):
                raise NormalizedInputError("input_changed")
            if before.st_size > max_bytes:
                raise NormalizedInputError("input_too_large")
            chunks = []
            remaining = max_bytes + 1
            while remaining:
                chunk = os.read(fd, min(remaining, 65536))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            after = os.fstat(fd)
            final = os.lstat(path)
            if _identity(before) != _identity(after) or _identity(after) != _identity(final):
                raise NormalizedInputError("input_changed")
            if remaining == 0:
                raise NormalizedInputError("input_too_large")
            raw = b"".join(chunks)
            if len(raw) != after.st_size:
                raise NormalizedInputError("input_changed")
            return raw
        finally:
            os.close(fd)
    except NormalizedInputError:
        raise
    except (OSError, ValueError, TypeError):
        raise NormalizedInputError("input_unavailable") from None


def read_normalized_events(
    path: str | Path,
    *,
    max_bytes: int = 16 * 1024 * 1024,
    max_events: int = 100000,
    max_sessions: int = 10000,
) -> dict[str, Any]:
    """Read bounded, validated CSV and project into private-ID-free session rows.

    Only the input SHA depends on raw CSV order or source IDs. The projection
    digest hashes the canonical aggregate multiset, preserving multiplicity.
    Rows are Spark-compatible tuples: synthetic session key, date, UTC hour,
    any-purchase label, count of purchase events.
    """
    if any(type(n) is not int or n <= 0 for n in (max_bytes, max_events, max_sessions)):
        raise NormalizedInputError("invalid_limits")
    raw = _read_bounded(path, max_bytes)
    try:
        decoded = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise NormalizedInputError("invalid_utf8") from None
    reader = csv.reader(io.StringIO(decoded, newline=""), strict=True)
    sessions: dict[str, tuple[datetime, int]] = {}
    event_count = 0
    try:
        if next(reader, None) != _HEADER:
            raise NormalizedInputError("invalid_header")
        for record in reader:
            if len(record) != 3 or record == _HEADER:
                raise NormalizedInputError("invalid_row")
            source_id, timestamp, name = record
            if _SESSION.fullmatch(source_id) is None:
                raise NormalizedInputError("invalid_session_id")
            if _TIMESTAMP.fullmatch(timestamp) is None:
                raise NormalizedInputError("invalid_timestamp")
            try:
                instant = datetime.fromisoformat(timestamp[:-1])
            except ValueError:
                raise NormalizedInputError("invalid_timestamp") from None
            if name not in ("purchase", "other"):
                raise NormalizedInputError("invalid_event_name")
            event_count += 1
            if event_count > max_events:
                raise NormalizedInputError("too_many_events")
            prior = sessions.get(source_id)
            if prior is None:
                if len(sessions) >= max_sessions:
                    raise NormalizedInputError("too_many_sessions")
                sessions[source_id] = (instant, int(name == "purchase"))
            else:
                sessions[source_id] = (min(prior[0], instant), prior[1] + int(name == "purchase"))
    except csv.Error:
        raise NormalizedInputError("invalid_row") from None

    if not event_count:
        raise NormalizedInputError("no_events")
    projection = sorted(
        (instant.date(), instant.hour, int(purchases > 0), purchases)
        for instant, purchases in sessions.values()
    )
    canonical = json.dumps(
        [(day.isoformat(), hour, label, purchases) for day, hour, label, purchases in projection],
        separators=(",", ":"), ensure_ascii=True,
    ).encode("ascii")
    return {
        "input_sha256": hashlib.sha256(raw).hexdigest(),
        "projection_sha256": hashlib.sha256(canonical).hexdigest(),
        "event_count": event_count,
        "session_count": len(projection),
        "converted_sessions": sum(row[2] for row in projection),
        "rows": [
            (f"import-session-{index:05d}", *row)
            for index, row in enumerate(projection, 1)
        ],
    }
