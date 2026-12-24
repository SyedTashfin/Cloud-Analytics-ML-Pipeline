"""Experimental, bounded JVM-side conversion aggregation (not the v1 pack API).

Only aggregate counts and bounded grouped typed tuple multiplicities cross the
JVM/driver boundary. Raw selected session identifiers stay in Spark. Metadata
checks detect ordinary source changes; require an immutable operator snapshot.
The on-disk input byte limit is not a decompression, scan-row, or CPU guarantee.
"""
from __future__ import annotations

from datetime import date
from fractions import Fraction
import hashlib
from pathlib import Path
import stat
from typing import Any

from .local_runtime import require_owned_local_session
from .packs import _metadata_snapshot
from .registry import canonical_bytes, canonical_sha256
from .spark_input import _parse_periods, _project_features

MAX_SELECTED_ROWS = 100_000
MAX_GROUPS = 20_000
MAX_FILES = 256
MAX_SCAN_BYTES = 128 * 1024 * 1024
_MIN_PERIOD = 20
_MIN_COHORT = 10
_PERIODS = ("before", "after")
_COHORTS = ("am", "pm")


class AggregationError(ValueError):
    """Fixed refusal code; never contains raw identifiers or source paths."""


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise AggregationError(code)


def _limits(selected: int, groups: int, files: int, scan_bytes: int) -> None:
    for value, maximum in ((selected, MAX_SELECTED_ROWS), (groups, MAX_GROUPS),
                           (files, MAX_FILES), (scan_bytes, MAX_SCAN_BYTES)):
        _require(type(value) is int and 1 <= value <= maximum, "invalid_limits")


def bounded_metadata(project_root: Path, *, max_files: int, max_scan_bytes: int) -> list:
    """Check all ordinary entries and on-disk regular-file byte totals."""
    try:
        snapshot = _metadata_snapshot(project_root)
        regular = [entry for entry in snapshot if stat.S_ISREG(entry[-1])]
        _require(len(regular) <= max_files and len(snapshot) <= max_files * 2 + 1,
                 "scan_file_limit")
        _require(sum(entry[3] for entry in regular) <= max_scan_bytes, "scan_byte_limit")
        return snapshot
    except AggregationError:
        raise
    except Exception:
        raise AggregationError("source_snapshot_refused") from None


def projection_fingerprints(groups: list[tuple[str, int, int, int, int]]) -> dict[str, Any]:
    """Distinct grouped digest and exactly streamed v1 analytical projection encoding.

    Grouped tuples are (ISO date, hour, binary label, purchase count, count).
    V1 hashes the JSON array of sorted repeated 4-tuples. Stream precisely the
    same bytes without constructing the expanded row array. This does not make
    a v2 calculation a v1 pack, nor reuse its evidence IDs.
    """
    _require(type(groups) is list and 0 < len(groups) <= MAX_GROUPS, "group_limit_exceeded")
    seen = set()
    total = 0
    for group in groups:
        _require(type(group) is tuple and len(group) == 5, "invalid_group")
        day, hour, label, purchases, count = group
        try:
            valid_day = type(day) is str and date.fromisoformat(day).isoformat() == day
        except ValueError:
            valid_day = False
        _require(valid_day and type(hour) is int and 0 <= hour <= 23
                 and type(label) is int and label in (0, 1)
                 and type(purchases) is int and 0 <= purchases <= 2**63 - 1
                 and label == int(purchases > 0) and type(count) is int and count > 0,
                 "invalid_group")
        _require(group[:4] not in seen, "duplicate_group")
        seen.add(group[:4])
        total += count
        _require(total <= MAX_SELECTED_ROWS, "row_limit_exceeded")
    ordered = sorted(groups)
    grouped_sha = canonical_sha256({"profile": "grouped_projection_v2", "groups": ordered})
    stream = hashlib.sha256()
    stream.update(b"[")
    first = True
    for group in ordered:
        payload = canonical_bytes(group[:4])
        remaining = group[4]
        if first:
            stream.update(payload)
            first = False
            remaining -= 1
        repeated = b"," + payload
        while remaining:
            chunk = min(remaining, 256)
            stream.update(repeated * chunk)
            remaining -= chunk
    stream.update(b"]")
    return {"grouped_projection_v2_sha256": grouped_sha,
            "v1_projection_encoding_sha256": stream.hexdigest(),
            "group_count": len(groups), "row_count": total}


def calculate(counts: dict[str, dict[str, tuple[int, int]]]) -> dict:
    """Independent Fraction arithmetic from exactly four integer count pairs.

    Counts are (converted, sessions). Low sample sizes abstain without exposing
    estimates. Output is experimental aggregate comparison, not evidence IDs.
    """
    _require(type(counts) is dict and set(counts) == set(_PERIODS), "invalid_counts")
    for period in _PERIODS:
        _require(type(counts[period]) is dict and set(counts[period]) == set(_COHORTS),
                 "invalid_counts")
        for pair in counts[period].values():
            _require(type(pair) is tuple and len(pair) == 2, "invalid_counts")
            n, d = pair
            _require(type(n) is int and type(d) is int and 0 <= n <= d <= MAX_SELECTED_ROWS,
                     "invalid_counts")
    totals = {p: tuple(sum(counts[p][c][i] for c in _COHORTS) for i in (0, 1)) for p in _PERIODS}
    row_count = sum(totals[p][1] for p in _PERIODS)
    _require(0 < row_count <= MAX_SELECTED_ROWS, "invalid_counts")
    if any(totals[p][1] < _MIN_PERIOD or min(v[1] for v in counts[p].values()) < _MIN_COHORT
           for p in _PERIODS):
        return {"status": "abstained", "reason": "insufficient_sessions"}
    def summary(pair):
        n, d = pair
        return {"numerator": n, "denominator": d, "rate": float(Fraction(n, d))}
    rates = {p: Fraction(*totals[p]) for p in _PERIODS}
    within = mix = Fraction()
    cohorts = []
    for cohort in _COHORTS:
        b, a = counts["before"][cohort], counts["after"][cohort]
        r0, r1 = Fraction(*b), Fraction(*a)
        w0, w1 = Fraction(b[1], totals["before"][1]), Fraction(a[1], totals["after"][1])
        delta = 100 * (r1 - r0)
        effect = (w0 + w1) * delta / 2
        composition = 50 * (w1 - w0) * (r0 + r1)
        within += effect
        mix += composition
        cohorts.append({"cohort": cohort, "before": summary(b), "after": summary(a),
                        "delta_pp": float(delta), "within_pp": float(effect), "mix_pp": float(composition)})
    delta = 100 * (rates["after"] - rates["before"])
    _require(delta == within + mix, "arithmetic_mismatch")
    return {"status": "verified", "reason": None,
            "before": summary(totals["before"]), "after": summary(totals["after"]),
            "delta_pp": float(delta), "within_pp": float(within), "mix_pp": float(mix),
            "cohorts": cohorts}


def _release_frames(*frames: Any) -> None:
    """Attempt every cache cleanup; do not skip later frames on a failure."""
    failed = False
    for frame in frames:
        if frame is not None:
            try:
                frame.unpersist(blocking=True)
            except Exception:
                failed = True
    if failed:
        raise AggregationError("session_features_cleanup_failed") from None


def aggregate(
    spark: Any, *, project_root: Path, periods: dict[str, list[str]],
    max_rows: int = MAX_SELECTED_ROWS, max_groups: int = MAX_GROUPS,
    max_files: int = MAX_FILES, max_scan_bytes: int = MAX_SCAN_BYTES,
) -> dict:
    """Aggregate one fixed local projection; no production API or Spark startup."""
    _limits(max_rows, max_groups, max_files, max_scan_bytes)
    try:
        windows = _parse_periods(periods)
    except Exception:
        raise AggregationError("invalid_periods") from None
    try:
        require_owned_local_session(spark)
        _require(spark.conf.get("spark.sql.session.timeZone") == "UTC"
                 and spark.conf.get("spark.sql.shuffle.partitions") == "2",
                 "local_spark_required")
    except Exception:
        raise AggregationError("local_spark_required") from None
    pre = bounded_metadata(project_root, max_files=max_files, max_scan_bytes=max_scan_bytes)
    from pyspark.sql import functions as F
    from pyspark.sql import types as T
    selected = grouped = None
    try:
        target = _project_features(project_root)
        frame = spark.read.parquet(target.as_uri())
        integral = (T.ByteType, T.ShortType, T.IntegerType, T.LongType)
        required = {"user_session": (T.StringType,), "session_date": (T.DateType,),
                    "hour_of_day": integral, "purchase_in_session": integral, "num_purchases": integral}
        for name, allowed in required.items():
            matches = [field for field in frame.schema.fields if field.name == name]
            _require(len(matches) == 1 and isinstance(matches[0].dataType, allowed),
                     "session_features_schema_invalid")
        sid, day, hour, label, purchases = (F.col(name) for name in (
            "user_session", "session_date", "hour_of_day", "purchase_in_session", "num_purchases",
        ))
        before, after = windows["before"], windows["after"]
        # Null dates anywhere are included for refusal even when not in windows.
        selected = (frame.where(day.isNull() | day.between(*before) | day.between(*after))
                    .select(*required).limit(max_rows + 1).cache())
        def invalid_count(condition, name):
            return F.sum(F.when(condition, F.lit(1)).otherwise(F.lit(0))).alias(name)
        validation = selected.agg(
            F.count("*").alias("n"), F.countDistinct(sid).alias("distinct_ids"),
            invalid_count(sid.isNull() | (F.length(F.trim(sid)) == 0) | (F.length(sid) > 1024),
                          "invalid_session_id"),
            invalid_count(day.isNull(), "invalid_session_date"),
            invalid_count(hour.isNull() | ~hour.between(0, 23), "invalid_hour"),
            invalid_count(label.isNull() | ~label.isin(0, 1), "invalid_purchase_label"),
            invalid_count(purchases.isNull() | (purchases < 0), "invalid_purchase_count"),
            invalid_count(label != (purchases > 0).cast("int"), "purchase_label_mismatch"),
        ).first()
        total = validation["n"]
        _require(total <= max_rows, "row_limit_exceeded")
        _require(total > 0, "no_selected_sessions")
        _require(validation["invalid_session_id"] == 0, "invalid_session_id")
        _require(validation["distinct_ids"] == total, "duplicate_session")
        for name in ("invalid_session_date", "invalid_hour", "invalid_purchase_label",
                     "invalid_purchase_count", "purchase_label_mismatch"):
            _require(validation[name] == 0, name)

        counts_frame = (selected.withColumn("period", F.when(day.between(*before), "before").otherwise("after"))
                        .withColumn("cohort", F.when(hour < 12, "am").otherwise("pm"))
                        .groupBy("period", "cohort").agg(F.sum(label.cast("long")).alias("converted"),
                                                        F.count("*").alias("sessions")))
        count_rows = counts_frame.limit(5).collect()
        _require(len(count_rows) <= 4, "group_count_mismatch")
        counts = {p: {c: (0, 0) for c in _COHORTS} for p in _PERIODS}
        for row in count_rows:
            counts[row["period"]][row["cohort"]] = (row["converted"], row["sessions"])
        _require(sum(v[1] for p in counts.values() for v in p.values()) == total, "row_count_mismatch")

        # Cardinality gate before collect; no original ID is in the grouped frame.
        grouped = (selected.groupBy("session_date", "hour_of_day", "purchase_in_session",
                                    "num_purchases").count().limit(max_groups + 1).cache())
        number_groups = grouped.count()
        _require(0 < number_groups <= max_groups, "group_limit_exceeded")
        group_rows = grouped.collect()
        _require(len(group_rows) == number_groups, "group_count_mismatch")
        groups = [(row["session_date"].isoformat(), row["hour_of_day"], row["purchase_in_session"],
                   row["num_purchases"], row["count"]) for row in group_rows]
        fingerprints = projection_fingerprints(groups)
        _require(fingerprints["row_count"] == total, "row_count_mismatch")
        # Independent check that collected grouped multiplicities reconstruct the
        # exact JVM aggregate counts. No grouped rows or identifiers returned.
        reconstructed = {p: {c: [0, 0] for c in _COHORTS} for p in _PERIODS}
        for value, h, purchase, _, multiplicity in groups:
            p = "before" if before[0] <= date.fromisoformat(value) <= before[1] else "after"
            c = "am" if h < 12 else "pm"
            reconstructed[p][c][0] += purchase * multiplicity
            reconstructed[p][c][1] += multiplicity
        _require(all(tuple(reconstructed[p][c]) == counts[p][c] for p in _PERIODS for c in _COHORTS),
                 "aggregate_projection_mismatch")
        comparison = calculate(counts)
        result = {
            "profile": "experimental_spark_aggregation_v2",
            "metric": "session_conversion_daypart_v1",
            "periods": periods, "snapshot": fingerprints,
            "quality": {"valid": True, "cohort_counts": {p: {c: counts[p][c][1] for c in _COHORTS}
                                                        for p in _PERIODS}},
            "comparison": comparison,
        }
        post = bounded_metadata(project_root, max_files=max_files, max_scan_bytes=max_scan_bytes)
        _require(pre == post, "source_snapshot_changed")
        return result
    except AggregationError:
        raise
    except Exception:
        raise AggregationError("session_features_read_failed") from None
    finally:
        _release_frames(grouped, selected)
