#!/usr/bin/env python3
"""Run registered, deterministic conversion investigations and verify evidence packs."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from typing import Any, Iterator, Mapping

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from clickstream.investigation.registry import (  # noqa: E402
    RegistryError,
    canonical_bytes,
    definition_contract,
    load_registry,
)

MAX_PACK_BYTES = 64 * 1024
_SHA256 = re.compile(r"[a-f0-9]{64}", re.ASCII)


class PackCliError(ValueError):
    """Fixed public error code, never reproduces paths or input values."""


class _Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> None:
        raise PackCliError("invalid_arguments")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", allow_abbrev=False)
    listing.add_argument("--registry", required=True)
    run = commands.add_parser("run", allow_abbrev=False)
    run.add_argument("--registry", required=True)
    run.add_argument("--investigation", required=True)
    run.add_argument("--export")
    verify = commands.add_parser("verify", allow_abbrev=False)
    verify.add_argument("file")
    verify.add_argument("--expected-sha256")
    verify.add_argument("--check-source", action="store_true")
    verify.add_argument("--registry")
    return parser


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise PackCliError("duplicate_json_key")
        result[key] = value
    return result


def _reject_constant(_value: str) -> None:
    raise PackCliError("invalid_json_constant")


def read_pack_file(path: Path | str) -> dict[str, Any]:
    """Bounded, strict JSON read from a regular, non-symlink file."""
    try:
        if not hasattr(os, "O_NOFOLLOW"):
            raise PackCliError("file_boundary_unavailable")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise PackCliError("pack_file_not_regular")
            if info.st_size > MAX_PACK_BYTES:
                raise PackCliError("pack_file_too_large")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                encoded = handle.read(MAX_PACK_BYTES + 1)
            if len(encoded) > MAX_PACK_BYTES:
                raise PackCliError("pack_file_too_large")
        finally:
            os.close(fd)
    except PackCliError:
        raise
    except (OSError, ValueError, TypeError):
        raise PackCliError("pack_file_unavailable") from None
    try:
        pack = json.loads(encoded.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=_reject_constant)
        if not isinstance(pack, dict):
            raise PackCliError("invalid_pack_json")
        # Also rejects finite-overflow numbers (e.g. 1e9999), and escaped lone surrogates.
        canonical_bytes(pack)
        return pack
    except PackCliError:
        raise
    except (RegistryError, UnicodeError, ValueError, RecursionError):
        raise PackCliError("invalid_pack_json") from None


def _encode(output: Any) -> bytes:
    try:
        encoded = canonical_bytes(output) + b"\n"
    except RegistryError:
        raise PackCliError("invalid_output") from None
    if len(encoded) > MAX_PACK_BYTES:
        raise PackCliError("output_too_large")
    return encoded


def export_pack(path: Path | str, encoded: bytes) -> None:
    """Atomic no-overwrite publication; the temp inode never has broad permissions."""
    target = Path(path)
    if len(encoded) > MAX_PACK_BYTES:
        raise PackCliError("output_too_large")
    temp_name: str | None = None
    dir_fd: int | None = None
    try:
        if not target.name or target.name in (".", "..") or not hasattr(os, "O_NOFOLLOW"):
            raise PackCliError("export_unavailable")
        # Anchor the destination directory: never publish through a path swapped
        # after opening it, and reject a symlink at the final parent component.
        dir_fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        for _ in range(10):
            name = ".evidence-pack-" + os.urandom(16).hex()
            try:
                fd = os.open(
                    name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600, dir_fd=dir_fd,
                )
                temp_name = name
                break
            except FileExistsError:
                continue
        else:
            raise PackCliError("export_unavailable")
        with os.fdopen(fd, "wb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        # Hard linking has atomic create-if-absent semantics even if another
        # process creates a destination (including a symlink) concurrently.
        os.link(temp_name, target.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd,
                follow_symlinks=False)
    except FileExistsError:
        raise PackCliError("export_exists") from None
    except PackCliError:
        raise
    except (OSError, ValueError, TypeError):
        raise PackCliError("export_unavailable") from None
    finally:
        if temp_name is not None and dir_fd is not None:
            try:
                os.unlink(temp_name, dir_fd=dir_fd)
            except OSError:
                # The destination may already have been successfully published.
                # Never remove the destination to undo a cleanup failure.
                pass
        if dir_fd is not None:
            os.close(dir_fd)


@contextmanager
def _spark_session(definition: dict[str, Any]) -> Iterator[Any]:
    if definition["source"] == "synthetic":
        yield None
        return
    from clickstream.investigation.local_runtime import (
        LocalRuntimeError, require_fresh_local_runtime, require_owned_local_session,
    )

    try:
        require_fresh_local_runtime()
    except LocalRuntimeError as exc:
        raise PackCliError(str(exc)) from None
    try:
        from pyspark.sql import SparkSession
    except ImportError:
        raise PackCliError("pyspark_not_installed") from None
    with tempfile.TemporaryDirectory(prefix="clickstream-pack-spark-") as scratch:
        spark = None
        try:
            spark = (
                SparkSession.builder.master("local[2]")
                .appName("clickstream-investigation-pack")
                .config("spark.ui.enabled", "false")
                .config("spark.ui.showConsoleProgress", "false")
                .config("spark.driver.host", "127.0.0.1")
                .config("spark.driver.bindAddress", "127.0.0.1")
                .config("spark.sql.session.timeZone", "UTC")
                .config("spark.sql.shuffle.partitions", "2")
                .config("spark.default.parallelism", "2")
                .config("spark.sql.warehouse.dir", str(Path(scratch) / "warehouse"))
                .config("spark.hadoop.fs.defaultFS", "file:///")
                .getOrCreate()
            )
            try:
                require_owned_local_session(spark)
            except LocalRuntimeError as exc:
                raise PackCliError(str(exc)) from None
            spark.sparkContext.setLogLevel("ERROR")
            yield spark
        finally:
            if spark is not None:
                spark.stop()


def execute_registered(
    registry: Mapping[str, dict[str, Any]], investigation_id: str, *, project_root: Path = ROOT,
) -> dict[str, Any]:
    """Run one fixed registry definition. Does not export files or accept SQL/models."""
    from clickstream.investigation.packs import PackError, build_pack

    if not isinstance(investigation_id, str) or investigation_id not in registry:
        raise PackCliError("unknown_investigation")
    try:
        definition = definition_contract(registry[investigation_id])
        with _spark_session(definition) as spark:
            return build_pack(definition, project_root=project_root, spark=spark)
    except PackCliError:
        raise
    except (RegistryError, PackError):
        raise PackCliError("investigation_refused") from None
    except Exception:
        raise PackCliError("investigation_failed") from None


def _dispatch(args: argparse.Namespace) -> bytes:
    from clickstream.investigation.packs import PackError, verify_pack, verify_source

    if args.command == "list":
        registry = load_registry(args.registry)
        # Registry titles are display-only untrusted strings and are not needed
        # for identification. The list reveals only supported definition fields.
        return _encode({"investigations": [
            definition_contract(registry[key]) for key in sorted(registry)
        ]})
    if args.command == "run":
        pack = execute_registered(load_registry(args.registry), args.investigation)
        encoded = _encode(pack)
        if args.export is not None:
            export_pack(args.export, encoded)
        return encoded
    if bool(args.registry) != args.check_source:
        raise PackCliError("invalid_arguments")
    if args.expected_sha256 is not None and not _SHA256.fullmatch(args.expected_sha256):
        raise PackCliError("invalid_expected_digest")
    pack = read_pack_file(args.file)
    try:
        report = {
            **verify_pack(pack, expected_pack_sha256=args.expected_sha256),
            "expected_digest_matched": args.expected_sha256 is not None,
            "integrity_scope": "aggregate_self_consistency_not_authorship_or_source_authenticity",
        }
        if args.check_source:
            registry = load_registry(args.registry)
            definition = definition_contract(pack["definition"])
            selected = registry.get(definition["id"])
            if selected is None or definition_contract(selected) != definition:
                raise PackCliError("definition_not_registered")
            with _spark_session(definition) as spark:
                report = {
                    "verification": report,
                    "source_verification": verify_source(pack, selected, ROOT, spark),
                }
        return _encode(report)
    except PackCliError:
        raise
    except PackError:
        raise PackCliError("verification_refused") from None


@contextmanager
def _quiet_cli() -> Iterator[None]:
    """Do not leak Spark/JVM diagnostics, source paths or credentials to CLI streams."""
    sys.stdout.flush()
    sys.stderr.flush()
    with open(os.devnull, "wb") as sink:
        saved = [os.dup(1), os.dup(2)]
        try:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
            yield
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            for dest, old in zip((1, 2), saved):
                os.dup2(old, dest)
                os.close(old)


def main(argv: list[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
        with _quiet_cli():
            encoded = _dispatch(args)
        sys.stdout.buffer.write(encoded)
        return 0
    except PackCliError as exc:
        error = str(exc)
    except RegistryError:
        error = "registry_refused"
    except Exception:
        error = "operation_failed"
    sys.stderr.write(json.dumps({"error": error}, separators=(",", ":")) + "\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
