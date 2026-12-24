#!/usr/bin/env python3
"""Operator-only normalized event import to the fixed, NEW session_features export.

No overwrite. Do not run investigations during import. The operator must supply
complete sessions, keep the project tree under their control, and keep the input
immutable, including its trusted parent directory. No filesystem transaction or
adversarial same-user sandbox is offered. A publication_uncertain result means
a complete file may already be visible: inspect it; do not retry automatically
or delete the destination. Receipt digests may be sensitive, and the complete-
sessions flag is an operator attestation, not proof of completeness.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from clickstream.investigation import normalized_events  # noqa: E402
from clickstream.investigation.registry import canonical_sha256  # noqa: E402

TARGET = "session_features"
SCHEMA_NAMES = ("user_session", "session_date", "hour_of_day", "purchase_in_session", "num_purchases")


class ImportErrorSafe(ValueError):
    """Fixed code only; never includes source paths, row values or Spark logs."""


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise ImportErrorSafe("invalid_arguments")


def _same_inode(a, b):
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _assert_same_directory(path: Path, fd: int) -> None:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or not _same_inode(info, os.fstat(fd)):
        raise ImportErrorSafe("unsafe_project_tree")


@contextmanager
def _processed_directory(project_root: Path):
    """Open canonical directory components without following their symlinks."""
    descriptors = []
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        root = project_root.resolve(strict=True)
        fd = os.open(root, flags)
        descriptors.append(fd)
        current = root
        for name in ("data", "processed"):
            try:
                os.mkdir(name, mode=0o700, dir_fd=fd)
            except FileExistsError:
                pass
            fd = os.open(name, flags, dir_fd=fd)
            descriptors.append(fd)
            current = current / name
            _assert_same_directory(current, fd)
        yield current, fd
    except ImportErrorSafe:
        raise
    except OSError:
        raise ImportErrorSafe("unsafe_project_tree") from None
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


def _assert_absent(fd: int):
    try:
        os.stat(TARGET, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise ImportErrorSafe("destination_exists")


def _fsync_directory(fd: int) -> None:
    try:
        os.fsync(fd)
    except OSError as exc:
        # Some filesystems reject syncing directory descriptors.
        if exc.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EBADF):
            raise


@contextmanager
def _quiet_spark():
    """Capture neither private failures nor Spark startup output in protocol/CLI."""
    sys.stdout.flush()
    sys.stderr.flush()
    saved = [os.dup(1), os.dup(2)]
    try:
        with open(os.devnull, "wb") as silence:
            os.dup2(silence.fileno(), 1)
            os.dup2(silence.fileno(), 2)
            yield
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        for fd, original in zip((1, 2), saved):
            os.dup2(original, fd)
            os.close(original)


def _schema():
    from pyspark.sql import types as T
    types = (T.StringType(), T.DateType(), T.IntegerType(), T.IntegerType(), T.LongType())
    return T.StructType([T.StructField(name, kind, False) for name, kind in zip(SCHEMA_NAMES, types)])


def _projection(rows) -> str:
    return canonical_sha256(sorted((r[1].isoformat(), r[2], r[3], r[4]) for r in rows))


def _write_and_verify(stage: Path, parsed: dict) -> Path:
    from pyspark.sql import SparkSession
    spark = None
    output = stage / "parquet"
    with _quiet_spark():
        try:
            spark = (
                SparkSession.builder.master("local[2]").appName("normalized-events-import")
                .config("spark.ui.enabled", "false")
                .config("spark.ui.showConsoleProgress", "false")
                .config("spark.driver.host", "127.0.0.1")
                .config("spark.driver.bindAddress", "127.0.0.1")
                .config("spark.sql.session.timeZone", "UTC")
                .config("spark.sql.shuffle.partitions", "2")
                .config("spark.default.parallelism", "2")
                .config("spark.sql.warehouse.dir", str(stage / "warehouse"))
                .config("spark.hadoop.fs.defaultFS", "file:///")
                .getOrCreate()
            )
            spark.sparkContext.setLogLevel("ERROR")
            if (
                spark.sparkContext.master != "local[2]"
                or spark.sparkContext.getConf().get("spark.driver.host", "") != "127.0.0.1"
                or spark.sparkContext.getConf().get("spark.driver.bindAddress", "") != "127.0.0.1"
            ):
                raise ImportErrorSafe("local_spark_required")
            schema = _schema()
            spark.createDataFrame(parsed["rows"], schema).coalesce(1).write.mode("error").parquet(str(output))
            readback = spark.read.parquet(output.as_uri())
            if [(f.name, f.dataType) for f in readback.schema] != [(f.name, f.dataType) for f in schema]:
                raise ImportErrorSafe("stage_schema_mismatch")
            rows = readback.limit(parsed["session_count"] + 1).collect()
            if len(rows) != parsed["session_count"]:
                raise ImportErrorSafe("stage_count_mismatch")
            if _projection(rows) != parsed["projection_sha256"]:
                raise ImportErrorSafe("stage_projection_mismatch")
            if sorted(tuple(row) for row in rows) != sorted(parsed["rows"]):
                raise ImportErrorSafe("stage_rows_mismatch")
        finally:
            if spark is not None:
                spark.stop()
    candidates = list(output.glob("*.parquet"))
    if len(candidates) != 1 or not stat.S_ISREG(candidates[0].lstat().st_mode):
        raise ImportErrorSafe("stage_file_mismatch")
    return candidates[0]


def _publish(source: Path, processed: Path, processed_fd: int) -> None:
    """Exclusive target directory plus atomic, no-replace single-file link."""
    _assert_same_directory(processed, processed_fd)
    _assert_absent(processed_fd)
    source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
    target_fd = None
    created = False
    linked = False
    created_stat = None
    try:
        source_info = os.fstat(source_fd)
        if not stat.S_ISREG(source_info.st_mode) or not _same_inode(source_info, source.lstat()):
            raise ImportErrorSafe("stage_file_mismatch")
        os.fchmod(source_fd, 0o600)
        os.fsync(source_fd)
        try:
            os.mkdir(TARGET, mode=0o700, dir_fd=processed_fd)
        except FileExistsError:
            raise ImportErrorSafe("destination_exists") from None
        created = True
        created_stat = os.stat(TARGET, dir_fd=processed_fd, follow_symlinks=False)
        target_fd = os.open(TARGET, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=processed_fd)
        if not _same_inode(created_stat, os.fstat(target_fd)):
            raise ImportErrorSafe("unsafe_project_tree")
        os.fchmod(target_fd, 0o700)
        # Source is a private staged regular file; link fails if another writer
        # placed a file with this name. A reader never sees partial file bytes.
        os.link(source, "part-00000.parquet", dst_dir_fd=target_fd, follow_symlinks=False)
        linked = True
        if not _same_inode(source_info, os.stat("part-00000.parquet", dir_fd=target_fd, follow_symlinks=False)):
            raise ImportErrorSafe("publication_uncertain")
        _assert_same_directory(processed, processed_fd)
        _assert_same_directory(processed / TARGET, target_fd)
        _fsync_directory(target_fd)
        _fsync_directory(processed_fd)
    except ImportErrorSafe:
        raise
    except OSError:
        raise ImportErrorSafe("publication_uncertain" if linked else "publication_failed") from None
    finally:
        if target_fd is not None:
            os.close(target_fd)
        os.close(source_fd)
        if created and not linked and created_stat is not None:
            # Remove ONLY our still-empty directory; never delete data or a
            # competing directory. A nonempty directory is retained.
            try:
                current = os.stat(TARGET, dir_fd=processed_fd, follow_symlinks=False)
                if _same_inode(created_stat, current):
                    os.rmdir(TARGET, dir_fd=processed_fd)
            except OSError:
                pass


def _require_local_environment() -> None:
    # The CLI creates its own Spark process. Do not attach to an inherited
    # gateway, permit Spark Connect, or load an external launcher/config/classpath.
    unsafe = (
        "SPARK_REMOTE", "SPARK_CONNECT_MODE_ENABLED", "SPARK_API_MODE",
        "PYSPARK_SUBMIT_ARGS", "SPARK_CONF_DIR", "SPARK_HOME", "SPARK_MASTER", "MASTER",
        "PYSPARK_GATEWAY_PORT", "PYSPARK_GATEWAY_SECRET", "SPARK_SUBMIT_OPTS",
        "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS",
        "PYSPARK_DRIVER_PYTHON_OPTS", "SPARK_LOCAL_HOSTNAME",
        "HADOOP_CONF_DIR", "YARN_CONF_DIR", "SPARK_DIST_CLASSPATH", "SPARK_CLASSPATH",
    )
    if any(name in os.environ for name in unsafe):
        raise ImportErrorSafe("unsafe_spark_environment")
    if os.environ.get("SPARK_LOCAL_IP", "127.0.0.1") != "127.0.0.1":
        raise ImportErrorSafe("unsafe_spark_environment")


def import_events(
    input_path: Path, *, project_root: Path = ROOT, complete_sessions: bool = False
) -> dict:
    if complete_sessions is not True:
        raise ImportErrorSafe("attestation_required")
    _require_local_environment()
    try:
        with _processed_directory(project_root) as (processed, fd):
            _assert_absent(fd)
            parsed = normalized_events.read_normalized_events(input_path)
            receipt = {
                "schema_version": 1,
                "complete_sessions_attested": True,
                "input_sha256": parsed["input_sha256"],
                "projection_sha256": parsed["projection_sha256"],
                "event_count": parsed["event_count"],
                "session_count": parsed["session_count"],
                "converted_sessions": parsed["converted_sessions"],
                "source_hashes": {
                    "import_normalized_events.py": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    "normalized_events.py": hashlib.sha256(Path(normalized_events.__file__).read_bytes()).hexdigest(),
                },
            }
            _assert_same_directory(processed, fd)
            with tempfile.TemporaryDirectory(prefix=".normalized-import-", dir=processed) as name:
                source = _write_and_verify(Path(name), parsed)
                _publish(source, processed, fd)
            return receipt
    except ImportErrorSafe:
        raise
    except normalized_events.NormalizedInputError:
        raise ImportErrorSafe("input_refused") from None
    except Exception:
        raise ImportErrorSafe("import_failed") from None


def main(argv: list[str] | None = None) -> int:
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--input", type=Path, required=True, help="Local normalized event CSV")
    parser.add_argument("--complete-sessions", action="store_true", required=True,
                        help="Attest that the CSV includes complete session histories")
    try:
        args = parser.parse_args(argv)
        print(json.dumps(import_events(args.input, complete_sessions=args.complete_sessions),
                         allow_nan=False, sort_keys=True))
        return 0
    except ImportErrorSafe as exc:
        print(f"normalized import: {exc}", file=sys.stderr)
        return 2
    except Exception:
        print("normalized import: import_failed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
