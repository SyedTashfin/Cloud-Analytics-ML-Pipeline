#!/usr/bin/env python3
"""Run or verify one complete operator-registry evidence bundle."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile

from investigation_pack import ROOT, PackCliError, _Parser, _quiet_cli, _unique_object, _reject_constant
from clickstream.investigation.batch import (
    BatchError, MAX_BUNDLE_BYTES, normalize_registry, verify_bundle,
)
from clickstream.investigation.registry import canonical_bytes, load_registry

TIMEOUT_SECONDS = 180
WORKER = ROOT / "scripts" / "run_investigation_batch_worker.py"


def _parse(raw: bytes) -> dict:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=_reject_constant)
        if type(value) is not dict:
            raise ValueError
        canonical_bytes(value)
        return value
    except Exception:
        raise BatchError("invalid_json") from None


def _encode(value: dict) -> bytes:
    raw = canonical_bytes(value) + b"\n"
    if len(raw) > MAX_BUNDLE_BYTES:
        raise BatchError("bundle_too_large")
    return raw


def read_bundle_file(path: Path | str) -> dict:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BUNDLE_BYTES:
                raise BatchError("bundle_file_refused")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                raw = handle.read(MAX_BUNDLE_BYTES + 1)
        finally:
            os.close(fd)
        if len(raw) > MAX_BUNDLE_BYTES:
            raise BatchError("bundle_file_refused")
        return _parse(raw)
    except BatchError:
        raise
    except Exception:
        raise BatchError("bundle_file_refused") from None


def _sync_directory(fd: int) -> None:
    try:
        os.fsync(fd)
    except OSError as exc:
        # Some filesystems do not support directory fsync.
        if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise


def export_bundle(path: Path | str, encoded: bytes) -> None:
    # Private 0600 inode and anchored directory. Never replace an existing target.
    if len(encoded) > MAX_BUNDLE_BYTES:
        raise BatchError("bundle_too_large")
    target = Path(path)
    tmp = None
    dfd = None
    linked = False
    try:
        if not target.name or target.name in (".", ".."):
            raise BatchError("export_refused")
        dfd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        name = ".evidence-bundle-" + os.urandom(16).hex()
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=dfd)
        tmp = name
        with os.fdopen(fd, "wb") as file:
            os.fchmod(file.fileno(), 0o600)
            file.write(encoded)
            file.flush()
            os.fsync(file.fileno())
        os.link(tmp, target.name, src_dir_fd=dfd, dst_dir_fd=dfd, follow_symlinks=False)
        linked = True
        os.unlink(tmp, dir_fd=dfd)
        tmp = None
        _sync_directory(dfd)
    except FileExistsError:
        raise BatchError("export_exists") from None
    except BatchError:
        raise
    except KeyboardInterrupt:
        # A signal immediately after link may precede the assignment to linked.
        # Check whether the final entry is our staged inode without following it.
        if not linked and tmp is not None and dfd is not None:
            try:
                staged = os.stat(tmp, dir_fd=dfd, follow_symlinks=False)
                final = os.stat(target.name, dir_fd=dfd, follow_symlinks=False)
                linked = (staged.st_dev, staged.st_ino) == (final.st_dev, final.st_ino)
            except OSError:
                pass
        if linked:
            raise BatchError("publication_uncertain") from None
        raise
    except Exception:
        # Once linked, the complete final inode is retained even on sync error.
        raise BatchError("publication_uncertain" if linked else "export_refused") from None
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp, dir_fd=dfd)
            except OSError:
                pass
        if dfd is not None:
            os.close(dfd)


def _environment(scratch: str) -> dict:
    env = {k: os.environ[k] for k in ("PATH", "JAVA_HOME", "LANG", "LC_ALL", "LC_CTYPE")
           if k in os.environ}
    env.update(HOME=scratch, TMPDIR=scratch, SPARK_LOCAL_IP="127.0.0.1",
               PYSPARK_PYTHON=sys.executable, PYSPARK_DRIVER_PYTHON=sys.executable,
               PYTHONNOUSERSITE="1")
    return env


def _kill_and_reap(proc: subprocess.Popen) -> None:
    # The worker is a new process-group leader. Kill descendants (e.g. the
    # local Spark JVM) even if the group leader has already exited.
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    finally:
        proc.wait()


class _Termination(KeyboardInterrupt):
    """Turn CLI SIGTERM into a normal cleanup path (not a raw traceback)."""


def _on_terminate(_signum, _frame):
    raise _Termination


@contextmanager
def _termination_handler():
    previous = signal.signal(signal.SIGTERM, _on_terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def run_bounded(registry: dict, *, timeout: float = TIMEOUT_SECONDS) -> dict:
    definitions = normalize_registry(registry)
    # List preserves insertion order across canonical JSON serialization.
    request = canonical_bytes(list(definitions.values()))
    try:
        with tempfile.TemporaryDirectory(prefix="clickstream-batch-") as scratch:
            with tempfile.TemporaryFile() as output:
                with subprocess.Popen([sys.executable, str(WORKER)], stdin=subprocess.PIPE,
                                      stdout=output, stderr=subprocess.DEVNULL,
                                      env=_environment(scratch), cwd=scratch,
                                      start_new_session=True) as proc:
                    try:
                        proc.communicate(request, timeout=timeout)
                    except subprocess.TimeoutExpired:
                        _kill_and_reap(proc)
                        raise BatchError("batch_timeout") from None
                    except BaseException:
                        _kill_and_reap(proc)
                        raise
                    if proc.returncode:
                        _kill_and_reap(proc)
                        raise BatchError("batch_worker_refused")
                output.seek(0)
                raw = output.read(MAX_BUNDLE_BYTES + 1)
        if len(raw) > MAX_BUNDLE_BYTES:
            raise BatchError("bundle_too_large")
        bundle = _parse(raw)
        verify_bundle(bundle, registry=definitions)
        return bundle
    except BatchError:
        raise
    except Exception:
        raise BatchError("batch_worker_refused") from None


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", allow_abbrev=False)
    run.add_argument("--registry", required=True)
    run.add_argument("--output")
    check = sub.add_parser("verify", allow_abbrev=False)
    check.add_argument("file")
    check.add_argument("--expected-sha256")
    check.add_argument("--check-source", action="store_true")
    check.add_argument("--registry")
    return parser


def _dispatch(args) -> bytes:
    if args.command == "run":
        encoded = _encode(run_bounded(load_registry(args.registry)))
        if args.output is not None:
            export_bundle(args.output, encoded)
        return encoded
    if bool(args.registry) != args.check_source:
        raise BatchError("invalid_arguments")
    if args.expected_sha256 is not None and not re.fullmatch(r"[a-f0-9]{64}", args.expected_sha256):
        raise BatchError("invalid_expected_digest")
    bundle = read_bundle_file(args.file)
    report = verify_bundle(bundle, expected_bundle_sha256=args.expected_sha256)
    if args.check_source:
        registry = load_registry(args.registry)
        verify_bundle(bundle, registry=registry)
        actual = run_bounded(registry)
        if actual["bundle_sha256"] != bundle["bundle_sha256"]:
            raise BatchError("source_mismatch")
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
    except (BatchError, PackCliError) as exc:
        error = str(exc)
    except KeyboardInterrupt:
        error = "batch_interrupted"
    except Exception:
        error = "operation_refused"
    sys.stderr.write(json.dumps({"error": error}, separators=(",", ":")) + "\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
