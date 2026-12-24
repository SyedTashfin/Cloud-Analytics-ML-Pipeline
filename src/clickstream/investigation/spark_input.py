"""Local, bounded adapter for the existing PySpark session feature export.

This is a trusted parent-process input boundary, not a model tool. It reads a
fixed project path and returns only the investigation schema. Spark hashes
session identifiers with an ephemeral salt before bounded collection; the
returned rows are deterministically ordered, with fresh case-local ordinals.
No raw session identifiers or user IDs are returned. The input directory must
be an operator-controlled, immutable snapshot during this read. The driver
collection limit is not a scan-byte limit or operating-system sandbox.
"""

from __future__ import annotations

import os
import secrets
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from .metrics import (
    APPROVED_QUESTION,
    MAX_ROWS,
    Case,
    SessionRow,
    valid_case_id,
    valid_question,
)

if TYPE_CHECKING:
    from pyspark.sql import SparkSession

_SESSION_FEATURES = ("data", "processed", "session_features")
_MAX_FILES = 10_000


class SparkInputError(ValueError):
    """An investigation input refused at the boundary, without row contents."""


def _project_features(project_root: str | Path) -> Path:
    """Resolve the canonical local export, rejecting symlinked input trees."""
    try:
        root = Path(project_root).resolve(strict=True)
        target = root
        if not root.is_dir():
            raise SparkInputError("project_root_invalid")
        for part in _SESSION_FEATURES:
            target = target / part
            if target.is_symlink() or not target.is_dir():
                raise SparkInputError("session_features_missing_or_unsafe")
        if not target.resolve(strict=True).is_relative_to(root):
            raise SparkInputError("session_features_missing_or_unsafe")

        files = 0

        def refuse_unreadable(_error: OSError) -> None:
            raise SparkInputError("session_features_missing_or_unsafe")

        for dirpath, dirs, names in os.walk(
            target, followlinks=False, onerror=refuse_unreadable
        ):
            current = Path(dirpath)
            if any((current / name).is_symlink() for name in (*dirs, *names)):
                raise SparkInputError("session_features_symlink")
            files += len(dirs) + len(names)
            if files > _MAX_FILES:
                raise SparkInputError("session_features_file_limit")
            if any(not (current / name).is_file() for name in names):
                raise SparkInputError("session_features_special_file")
        return target
    except (OSError, RuntimeError):
        raise SparkInputError("session_features_missing_or_unsafe") from None


def _parse_periods(periods: dict[str, list[str]]) -> dict[str, tuple[date, date]]:
    if not isinstance(periods, dict) or set(periods) != {"before", "after"}:
        raise SparkInputError("invalid_periods")
    parsed: dict[str, tuple[date, date]] = {}
    for name in ("before", "after"):
        bounds = periods[name]
        if not isinstance(bounds, list) or len(bounds) != 2:
            raise SparkInputError("invalid_periods")
        try:
            start, end = [date.fromisoformat(value) for value in bounds]
        except (ValueError, TypeError):
            raise SparkInputError("invalid_periods") from None
        if [start.isoformat(), end.isoformat()] != bounds or start > end:
            raise SparkInputError("invalid_periods")
        parsed[name] = (start, end)
    if parsed["before"][1] >= parsed["after"][0]:
        raise SparkInputError("invalid_periods")
    return parsed


def load_session_features_case(
    spark: SparkSession,
    *,
    project_root: str | Path,
    case_id: str,
    periods: dict[str, list[str]],
    question: str = APPROVED_QUESTION,
    max_rows: int = MAX_ROWS,
) -> Case:
    """Load exactly the requested periods from data/processed/session_features.

    Date windows are inclusive, disjoint, and chronological. Null dates cannot
    be assigned to either period, so they also cause refusal rather than being
    silently dropped. Selected rows must be unique by original user_session.
    Valid unselected dates are ignored. Spark checks the selected row limit
    before collecting and the bounded cached projection cannot exceed limit+1.
    This adapter never starts Spark, downloads a dataset, or contacts a model.
    """
    if not valid_case_id(case_id):
        raise SparkInputError("invalid_case_id")
    if not valid_question(question):
        raise SparkInputError("invalid_question")
    if type(max_rows) is not int or not 1 <= max_rows <= MAX_ROWS:
        raise SparkInputError("invalid_row_limit")
    windows = _parse_periods(periods)
    target = _project_features(project_root)

    master = spark.sparkContext.master
    if master != "local" and not master.startswith("local["):
        raise SparkInputError("local_spark_required")

    # Keep pyspark optional for CI and the agent-only runtime.
    from pyspark.sql import functions as F
    from pyspark.sql import types as T

    integral = (T.ByteType, T.ShortType, T.IntegerType, T.LongType)
    required_types = {
        "user_session": (T.StringType,),
        "session_date": (T.DateType,),
        "hour_of_day": integral,
        "purchase_in_session": integral,
        "num_purchases": integral,
    }
    projected = None
    try:
        frame = spark.read.parquet(target.as_uri())
        for name, allowed in required_types.items():
            matches = [field for field in frame.schema.fields if field.name == name]
            if len(matches) != 1 or not isinstance(matches[0].dataType, allowed):
                raise SparkInputError("session_features_schema_invalid")

        before, after = windows["before"], windows["after"]
        day = F.col("session_date")
        raw_sid = F.col("user_session")
        invalid_sid = (
            raw_sid.isNull()
            | (F.length(F.trim(raw_sid)) == 0)
            | (F.length(raw_sid) > 1024)
        )
        # Spark computes opaque digests; only these and the four typed metric
        # columns cross the JVM/driver boundary. Length check precedes hashing.
        opaque = F.when(
            ~invalid_sid, F.sha2(F.concat(F.lit(secrets.token_hex(32)), raw_sid), 256)
        )
        projected = (
            frame.where(day.isNull() | day.between(*before) | day.between(*after))
            .select(
                opaque.alias("opaque_session"),
                day,
                "hour_of_day",
                "purchase_in_session",
                "num_purchases",
            )
            .limit(max_rows + 1)
            .cache()
        )
        selected_count = projected.count()
        if selected_count > max_rows:
            raise SparkInputError("row_limit_exceeded")
        if selected_count == 0:
            raise SparkInputError("no_selected_sessions")
        selected = projected.collect()
        if len(selected) != selected_count or len(selected) > max_rows:
            raise SparkInputError("snapshot_changed")
    except SparkInputError:
        raise
    except Exception:
        # Spark exception messages can contain input paths or record values.
        raise SparkInputError("session_features_read_failed") from None
    finally:
        if projected is not None:
            try:
                projected.unpersist(blocking=True)
            except Exception:
                raise SparkInputError("session_features_cleanup_failed") from None

    seen: set[str] = set()
    metric_rows: list[tuple[str, int, int, int]] = []
    for row in selected:
        opaque_sid = row.opaque_session
        if not isinstance(opaque_sid, str):
            raise SparkInputError("invalid_session_id")
        if opaque_sid in seen:
            raise SparkInputError("duplicate_session")
        seen.add(opaque_sid)
        if type(row.session_date) is not date:
            raise SparkInputError("invalid_session_date")
        hour, label, purchases = (
            row.hour_of_day,
            row.purchase_in_session,
            row.num_purchases,
        )
        if type(hour) is not int or not 0 <= hour <= 23:
            raise SparkInputError("invalid_hour")
        if type(label) is not int or label not in (0, 1):
            raise SparkInputError("invalid_purchase_label")
        if type(purchases) is not int or purchases < 0:
            raise SparkInputError("invalid_purchase_count")
        if label != int(purchases > 0):
            raise SparkInputError("purchase_label_mismatch")
        metric_rows.append((row.session_date.isoformat(), hour, label, purchases))

    # Identical typed tuples produce the same case snapshot across Spark
    # partitions and repeated reads, regardless of original identifiers.
    rows: list[SessionRow] = [
        {
            "session_id": f"session-{index:05d}",
            "session_date": day,
            "hour_of_day": hour,
            "purchase_in_session": label,
            "num_purchases": purchases,
        }
        for index, (day, hour, label, purchases) in enumerate(
            sorted(metric_rows), start=1
        )
    ]
    return {
        "case_id": case_id,
        "periods": {name: list(bounds) for name, bounds in periods.items()},
        "rows": rows,
        "question": question,
    }
