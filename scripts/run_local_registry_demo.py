#!/usr/bin/env python3
"""Open a disposable local Metric Evidence demo using only frozen synthetic events."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from generate_registry_fixture import COLUMNS, EXPECTED, FIXTURE_SHA256, fixture_bytes  # noqa: E402
from run_evidence_pack_acceptance import check_oracle, _claims_from_oracle  # noqa: E402

MAX_STATIC_BYTES = 16 * 1024 * 1024
MAX_FILES = 256
STEP_TIMEOUT = 100
_SCRIPT_NAMES = (
    "import_normalized_events.py", "investigate_conversion.py", "investigation_pack.py",
    "run_investigation_pack_worker.py", "serve_investigation.py", "serve_investigation_mcp.py",
)
_INVESTIGATION_MODULES = (
    "__init__.py", "fixtures.py", "fixtures_v2.py", "metrics.py", "normalized_events.py",
    "packs.py", "registry.py", "spark_input.py", "agents.py", "orchestration.py", "worker.py",
    "local_runtime.py",
)
_STATIC_SUFFIXES = {".html", ".js", ".css", ".json", ".svg", ".png", ".jpg",
                    ".webp", ".ico", ".woff", ".woff2", ".ttf", ".avif"}
_SYNTHETIC_ID = re.compile(r"synthetic-[1-4]-[01]-[0-9]{3}")


class DemoError(RuntimeError):
    """Fixed diagnostic only; no private paths, source content or child output."""


class Parser(argparse.ArgumentParser):
    def error(self, _message: str) -> None:
        raise DemoError("invalid_arguments")


def normalized_fixture() -> bytes:
    raw = fixture_bytes()
    if hashlib.sha256(raw).hexdigest() != FIXTURE_SHA256 or len(raw) > 256 * 1024:
        raise DemoError("fixture_identity_changed")
    source = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True)
    if tuple(source.fieldnames or []) != COLUMNS:
        raise DemoError("invalid_fixture")
    result = io.StringIO(newline="")
    writer = csv.writer(result, lineterminator="\n")
    writer.writerow(("session_id", "event_timestamp_utc", "event_name"))
    count = 0
    sessions: set[str] = set()
    for row in source:
        if set(row) != set(COLUMNS) or any(value is None for value in row.values()):
            raise DemoError("invalid_fixture")
        identifier = row["user_session"]
        if not _SYNTHETIC_ID.fullmatch(identifier) or row["event_type"] not in ("purchase", "view", "cart"):
            raise DemoError("invalid_fixture")
        timestamp = datetime.strptime(row["event_time"], "%Y-%m-%d %H:%M:%S").isoformat() + "Z"
        writer.writerow((identifier, timestamp, "purchase" if row["event_type"] == "purchase" else "other"))
        sessions.add(identifier)
        count += 1
        if count > 1000:
            raise DemoError("fixture_size_mismatch")
    if count != 959 or len(sessions) != 400:
        raise DemoError("fixture_size_mismatch")
    return result.getvalue().encode("utf-8")


class Copier:
    """Copy bounded, explicitly allowed source/static files into a private tree."""

    def __init__(self) -> None:
        self.bytes = 0
        self.files = 0
        self.entries = 0

    def file(self, source: Path, target: Path) -> None:
        try:
            # Final component checked both before and after nofollow open.
            original = source.lstat()
            if not stat.S_ISREG(original.st_mode):
                raise DemoError("unsafe_copy_source")
            if self.files >= MAX_FILES or original.st_size > MAX_STATIC_BYTES - self.bytes:
                raise DemoError("copy_limit_exceeded")
            fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                actual = os.fstat(fd)
                if (original.st_dev, original.st_ino, original.st_size) != (
                    actual.st_dev, actual.st_ino, actual.st_size,
                ) or not stat.S_ISREG(actual.st_mode):
                    raise DemoError("unsafe_copy_source")
                with os.fdopen(fd, "rb", closefd=False) as handle:
                    data = handle.read(original.st_size + 1)
                if len(data) != original.st_size:
                    raise DemoError("unsafe_copy_source")
                if os.fstat(fd).st_mtime_ns != actual.st_mtime_ns:
                    raise DemoError("unsafe_copy_source")
            finally:
                os.close(fd)
            if not target.parent.is_dir():
                target.parent.mkdir(parents=True)
            with target.open("xb") as handle:
                handle.write(data)
            self.bytes += len(data)
            self.files += 1
        except DemoError:
            raise
        except OSError:
            raise DemoError("unsafe_copy_source") from None

    def directory(self, source: Path, target: Path, suffixes: set[str]) -> None:
        try:
            if not stat.S_ISDIR(source.lstat().st_mode):
                raise DemoError("unsafe_copy_source")
            target.mkdir(parents=True, exist_ok=False)
            for entry in source.iterdir():
                self.entries += 1
                if self.entries > MAX_FILES:
                    raise DemoError("copy_limit_exceeded")
                if entry.name in ("__pycache__", ".DS_Store", ".pytest_cache"):
                    continue
                # No traversal, links or special files even for skipped suffixes.
                if not re.fullmatch(r"[A-Za-z0-9_.-]+", entry.name) or entry.name in (".", ".."):
                    raise DemoError("unsafe_copy_source")
                info = entry.lstat()
                destination = target / entry.name
                if stat.S_ISDIR(info.st_mode):
                    self.directory(entry, destination, suffixes)
                elif stat.S_ISREG(info.st_mode):
                    if entry.suffix in suffixes:
                        self.file(entry, destination)
                else:
                    raise DemoError("unsafe_copy_source")
        except DemoError:
            raise
        except OSError:
            raise DemoError("unsafe_copy_source") from None


def _directory(path: Path) -> None:
    try:
        if not stat.S_ISDIR(path.lstat().st_mode):
            raise DemoError("unsafe_copy_source")
    except OSError:
        raise DemoError("unsafe_copy_source") from None


def prepare_tree(project: Path, *, include_ui: bool, source_root: Path = ROOT) -> Path:
    copier = Copier()
    # Source tree is operator-controlled; explicitly deny symlinked ancestors
    # beneath the canonical root. No data, config, credentials or .git copied.
    for sub in ("src", "src/clickstream", "src/clickstream/investigation", "scripts", "examples"):
        _directory(source_root / sub)
    copier.file(source_root / "src/clickstream/__init__.py", project / "src/clickstream/__init__.py")
    for name in _INVESTIGATION_MODULES:
        copier.file(source_root / "src/clickstream/investigation" / name,
                    project / "src/clickstream/investigation" / name)
    for name in _SCRIPT_NAMES:
        copier.file(source_root / "scripts" / name, project / "scripts" / name)
    registry = project / "registry.json"
    copier.file(source_root / "examples/registry.synthetic-pipeline.json", registry)
    if include_ui:
        _directory(source_root / "web")
        try:
            _directory(source_root / "web/dist")
            if not stat.S_ISREG((source_root / "web/dist/index.html").lstat().st_mode):
                raise DemoError("unsafe_copy_source")
        except OSError:
            raise DemoError("build_web_first") from None
        except DemoError:
            if not (source_root / "web/dist").exists():
                raise DemoError("build_web_first") from None
            raise
        copier.directory(source_root / "web/dist", project / "web/dist", _STATIC_SUFFIXES)
        # Vite normally embeds replay. If an operator has generated only the
        # source public replay, include that fixed file in the disposable build.
        replay = project / "web/dist/replay.json"
        if not replay.exists() and (source_root / "web/public/replay.json").exists():
            _directory(source_root / "web/public")
            copier.file(source_root / "web/public/replay.json", replay)
    return registry


def _env(project: Path) -> dict[str, str]:
    permitted = ("PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "JAVA_HOME", "LANG", "LC_ALL")
    env = {key: os.environ[key] for key in permitted if key in os.environ}
    env.update(PYSPARK_PYTHON=sys.executable, PYSPARK_DRIVER_PYTHON=sys.executable,
               SPARK_LOCAL_IP="127.0.0.1", PYTHONNOUSERSITE="1",
               PYTHONPATH=str(project / "src"))
    return env


def _stop(process: subprocess.Popen, *, graceful: bool = True) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGINT if graceful else signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=STEP_TIMEOUT if graceful else 5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)


def _run(project: Path, args: list[str]) -> dict[str, Any]:
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen([sys.executable, *args], cwd=project, env=_env(project),
                              stdout=output, stderr=subprocess.DEVNULL,
                              start_new_session=True) as process:
            try:
                process.wait(timeout=STEP_TIMEOUT)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                _stop(process, graceful=False)
                raise
            if process.returncode:
                raise DemoError("demo_step_failed")
        output.seek(0)
        data = output.read(65537)
        if len(data) > 65536:
            raise DemoError("demo_step_output_limit")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise DemoError("demo_step_invalid_output")
        return result


def import_fixture(project: Path) -> dict[str, Any]:
    data = normalized_fixture()
    fd = os.open(project / "synthetic.csv", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    receipt = _run(project, ["scripts/import_normalized_events.py",
                            "--input", "synthetic.csv", "--complete-sessions"])
    if (receipt.get("event_count"), receipt.get("session_count"), receipt.get("converted_sessions"),
        receipt.get("input_sha256"), receipt.get("complete_sessions_attested")) != (
            959, 400, 28, hashlib.sha256(data).hexdigest(), True,
        ):
        raise DemoError("import_receipt_mismatch")
    (project / "synthetic.csv").unlink()
    return receipt


def check_demo(project: Path, registry: Path, receipt: dict[str, Any]) -> dict[str, Any]:
    summaries = []
    for identifier, expected in sorted(EXPECTED.items()):
        filename = identifier + ".json"
        pack = _run(project, ["scripts/investigation_pack.py", "run", "--registry", registry.name,
                              "--investigation", identifier, "--export", filename])
        check_oracle(pack, _claims_from_oracle(expected))
        verification = _run(project, ["scripts/investigation_pack.py", "verify", filename,
                                       "--expected-sha256", pack["pack_sha256"],
                                       "--check-source", "--registry", registry.name])
        if verification["source_verification"]["valid"] is not True:
            raise DemoError("source_verification_failed")
        summaries.append({
            "investigation_id": identifier, "status": pack["result"]["status"],
            "delta_pp": expected["delta_pp"], "pack_sha256": pack["pack_sha256"],
            "source_verified": True,
        })
    return {
        "status": "passed", "synthetic": True,
        "events": receipt["event_count"], "sessions": receipt["session_count"],
        "converted_sessions": receipt["converted_sessions"], "investigations": summaries,
    }


def serve_demo(project: Path, registry: Path, port: int) -> None:
    """Serve the actual HTTP handler, wait for owned child readiness and stop it."""
    # The server normally uses daemon handler threads. During shutdown wait
    # on the shared run lock (bounded child timeout) before disposing of data.
    body = """
from pathlib import Path
import sys
from serve_investigation import InvestigationServer
with InvestigationServer(int(sys.argv[1]), registry_path=Path(sys.argv[2])) as server:
    print("ready", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        if server.run_lock.acquire(timeout=95):
            server.run_lock.release()
"""
    env = _env(project)
    env["PYTHONPATH"] += os.pathsep + str(project / "scripts")
    with subprocess.Popen(
        [sys.executable, "-c", body, str(port), registry.name], cwd=project, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True,
    ) as process:
        try:
            assert process.stdout is not None
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=15) or process.stdout.readline(32).strip() != b"ready":
                    raise DemoError("demo_server_start_failed")
            print(f"Metric Evidence synthetic demo: http://127.0.0.1:{port}", flush=True)
            print("Press Ctrl-C to stop and remove the disposable demo.", flush=True)
            if process.wait():
                raise DemoError("demo_server_failed")
        except KeyboardInterrupt:
            return
        finally:
            _stop(process)


def main(argv: list[str] | None = None) -> int:
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check-only", action="store_true", help="Verify actual import and all three registered investigations; no UI required")
    parser.add_argument("--port", type=int, default=8778, help="Local loopback port (1024–65535)")
    try:
        args = parser.parse_args(argv)
        if not 1024 <= args.port <= 65535:
            raise DemoError("invalid_port")
        with tempfile.TemporaryDirectory(prefix="metric-evidence-demo-") as scratch:
            project = Path(scratch)
            registry = prepare_tree(project, include_ui=not args.check_only)
            receipt = import_fixture(project)
            if args.check_only:
                print(json.dumps(check_demo(project, registry, receipt), allow_nan=False, sort_keys=True))
            else:
                serve_demo(project, registry, args.port)
        return 0
    except DemoError as exc:
        print(f"local demo: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception:
        print("local demo: demo_failed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
