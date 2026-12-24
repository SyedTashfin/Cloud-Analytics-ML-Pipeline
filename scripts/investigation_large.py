#!/usr/bin/env python3
"""Experimental operator-only larger Parquet aggregation evidence.

Registry selects one approved local investigation. No raw-data path, model,
query, upload or public endpoint is accepted. Exports are private aggregate
evidence and must not be put in public or tracked directories.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile

from investigation_pack import (
    ROOT, PackCliError, _Parser, _quiet_cli, _unique_object, _reject_constant, read_pack_file,
)
from clickstream.investigation.registry import (
    RegistryError, canonical_bytes, definition_contract, load_registry,
)

MAX_PACK_BYTES = 64 * 1024
TIMEOUT_SECONDS = 180
WORKER = ROOT / "scripts" / "run_investigation_large_worker.py"


class LargeCliError(ValueError):
    """Fixed safe failure code."""


def _local_definition(definition: dict) -> dict:
    try:
        contract = definition_contract(definition)
    except RegistryError:
        raise LargeCliError("definition_refused") from None
    if contract["source"] != "local_session_features":
        raise LargeCliError("local_source_required")
    return contract


def _select(registry: dict, investigation_id: str) -> dict:
    if investigation_id not in registry:
        raise LargeCliError("unknown_investigation")
    return _local_definition(registry[investigation_id])


def _encode(value: dict) -> bytes:
    try:
        raw = canonical_bytes(value) + b"\n"
    except RegistryError:
        raise LargeCliError("invalid_output") from None
    if len(raw) > MAX_PACK_BYTES:
        raise LargeCliError("pack_too_large")
    return raw


def _parse(raw: bytes) -> dict:
    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                            parse_constant=_reject_constant)
        if type(result) is not dict:
            raise ValueError
        canonical_bytes(result)
        return result
    except Exception:
        raise LargeCliError("invalid_pack_json") from None


def _environment(scratch: str) -> dict:
    # The fixed subprocess owns its Spark session; no inherited gateway,
    # Connect configuration, launcher options, credentials or model endpoints.
    env = {name: os.environ[name] for name in ("PATH", "JAVA_HOME", "LANG", "LC_ALL", "LC_CTYPE")
           if name in os.environ}
    env.update(HOME=scratch, TMPDIR=scratch, SPARK_LOCAL_IP="127.0.0.1",
               PYSPARK_PYTHON=sys.executable, PYSPARK_DRIVER_PYTHON=sys.executable,
               PYTHONNOUSERSITE="1")
    return env


def _kill_and_reap(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    finally:
        proc.wait()


class _Termination(KeyboardInterrupt):
    pass


def _on_terminate(_signum, _frame):
    raise _Termination


@contextmanager
def _termination_handler():
    previous = signal.signal(signal.SIGTERM, _on_terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def run_bounded(definition: dict, *, timeout: float = TIMEOUT_SECONDS) -> dict:
    contract = _local_definition(definition)
    request = canonical_bytes(contract)
    try:
        with tempfile.TemporaryDirectory(prefix="clickstream-large-") as scratch:
            with tempfile.TemporaryFile() as output:
                with subprocess.Popen(
                    [sys.executable, str(WORKER)], stdin=subprocess.PIPE, stdout=output,
                    stderr=subprocess.DEVNULL, env=_environment(scratch), cwd=scratch,
                    start_new_session=True,
                ) as proc:
                    try:
                        proc.communicate(request, timeout=timeout)
                    except subprocess.TimeoutExpired:
                        _kill_and_reap(proc)
                        raise LargeCliError("investigation_timeout") from None
                    except BaseException:
                        _kill_and_reap(proc)
                        raise
                    if proc.returncode:
                        _kill_and_reap(proc)
                        raise LargeCliError("worker_refused")
                output.seek(0)
                raw = output.read(MAX_PACK_BYTES + 1)
        if len(raw) > MAX_PACK_BYTES:
            raise LargeCliError("pack_too_large")
        pack = _parse(raw)
        from clickstream.investigation.large_packs import verify_large_pack
        if pack.get("definition") != contract or not verify_large_pack(pack)["valid"]:
            raise LargeCliError("worker_pack_refused")
        return pack
    except LargeCliError:
        raise
    except Exception:
        raise LargeCliError("worker_pack_refused") from None


def _sync_directory(fd: int) -> None:
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise


def export_pack(path: Path | str, encoded: bytes) -> None:
    """Atomic no-replace 0600 output. Never remove a published complete file."""
    if len(encoded) > MAX_PACK_BYTES:
        raise LargeCliError("pack_too_large")
    target = Path(path)
    temp_name = None
    directory_fd = None
    linked = False
    try:
        if not target.name or target.name in (".", ".."):
            raise LargeCliError("export_refused")
        directory_fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        name = ".large-evidence-" + os.urandom(16).hex()
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                     dir_fd=directory_fd)
        temp_name = name
        with os.fdopen(fd, "wb") as file:
            os.fchmod(file.fileno(), 0o600)
            file.write(encoded)
            file.flush()
            os.fsync(file.fileno())
        os.link(temp_name, target.name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd,
                follow_symlinks=False)
        linked = True
        os.unlink(temp_name, dir_fd=directory_fd)
        temp_name = None
        _sync_directory(directory_fd)
    except FileExistsError:
        raise LargeCliError("publication_uncertain" if linked else "export_exists") from None
    except LargeCliError:
        raise
    except KeyboardInterrupt:
        if not linked and temp_name is not None and directory_fd is not None:
            try:
                staged = os.stat(temp_name, dir_fd=directory_fd, follow_symlinks=False)
                final = os.stat(target.name, dir_fd=directory_fd, follow_symlinks=False)
                linked = (staged.st_dev, staged.st_ino) == (final.st_dev, final.st_ino)
            except OSError:
                pass
        if linked:
            raise LargeCliError("publication_uncertain") from None
        raise
    except Exception:
        raise LargeCliError("publication_uncertain" if linked else "export_refused") from None
    finally:
        if temp_name is not None and directory_fd is not None:
            try:
                os.unlink(temp_name, dir_fd=directory_fd)
            except OSError:
                pass
        if directory_fd is not None:
            os.close(directory_fd)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    run = sub.add_parser("run", allow_abbrev=False)
    run.add_argument("--registry", required=True)
    run.add_argument("--investigation", required=True)
    run.add_argument("--output")
    check = sub.add_parser("verify", allow_abbrev=False)
    check.add_argument("file")
    check.add_argument("--expected-sha256")
    check.add_argument("--check-source", action="store_true")
    check.add_argument("--registry")
    return parser


def _dispatch(args) -> bytes:
    if args.command == "run":
        pack = run_bounded(_select(load_registry(args.registry), args.investigation))
        encoded = _encode(pack)
        if args.output is not None:
            export_pack(args.output, encoded)
        return encoded
    if bool(args.registry) != args.check_source:
        raise LargeCliError("invalid_arguments")
    if args.expected_sha256 is not None and not re.fullmatch(r"[a-f0-9]{64}", args.expected_sha256):
        raise LargeCliError("invalid_expected_digest")
    pack = read_pack_file(args.file)
    from clickstream.investigation.large_packs import LargePackError, verify_large_pack
    try:
        report = verify_large_pack(pack, expected_pack_sha256=args.expected_sha256)
    except LargePackError:
        raise LargeCliError("verification_refused") from None
    if args.check_source:
        registry = load_registry(args.registry)
        definition = _select(registry, pack["definition"]["id"])
        if definition != pack["definition"]:
            raise LargeCliError("definition_not_registered")
        actual = run_bounded(definition)
        if actual["pack_sha256"] != pack["pack_sha256"]:
            raise LargeCliError("source_mismatch")
        report["verification"] = "source"
    return _encode(report)


def main(argv=None) -> int:
    try:
        with _termination_handler():
            args = _parser().parse_args(argv)
            with _quiet_cli():
                raw = _dispatch(args)
            sys.stdout.buffer.write(raw)
            return 0
    except (LargeCliError, PackCliError) as exc:
        code = str(exc)
    except RegistryError:
        code = "registry_refused"
    except KeyboardInterrupt:
        code = "investigation_interrupted"
    except Exception:
        code = "operation_refused"
    sys.stderr.write(json.dumps({"error": code}, separators=(",", ":")) + "\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
