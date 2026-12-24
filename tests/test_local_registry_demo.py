"""Local demo bootstrap: normalization, copy safety and actual imported checks."""
from __future__ import annotations

import csv
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/run_local_registry_demo.py"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))
import run_local_registry_demo as demo  # noqa: E402
from generate_registry_fixture import fixture_bytes  # noqa: E402
from clickstream.investigation.normalized_events import read_normalized_events  # noqa: E402


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def test_normalization_preserves_every_synthetic_event_and_purchase(self):
        source = list(csv.DictReader(io.StringIO(fixture_bytes().decode())))
        normalized = list(csv.DictReader(io.StringIO(demo.normalized_fixture().decode())))
        self.assertEqual(len(normalized), len(source))
        self.assertEqual(set(normalized[0]), {"session_id", "event_timestamp_utc", "event_name"})
        for old, new in zip(source, normalized, strict=True):
            self.assertEqual(new["session_id"], old["user_session"])
            self.assertEqual(new["event_timestamp_utc"], old["event_time"].replace(" ", "T") + "Z")
            self.assertEqual(new["event_name"], "purchase" if old["event_type"] == "purchase" else "other")
        path = self.directory / "fixture.csv"
        path.write_bytes(demo.normalized_fixture())
        parsed = read_normalized_events(path)
        self.assertEqual((parsed["event_count"], parsed["session_count"], parsed["converted_sessions"]),
                         (959, 400, 28))

    def test_copy_rejects_symlink_and_limit(self):
        source = self.directory / "source"
        source.mkdir()
        (source / "file.py").write_text("safe")
        (source / "symlink.py").symlink_to(source / "file.py")
        with self.assertRaisesRegex(demo.DemoError, "unsafe_copy_source"):
            demo.Copier().directory(source, self.directory / "copy", {".py"})
        (source / "symlink.py").unlink()
        with patch.object(demo, "MAX_STATIC_BYTES", 1):
            with self.assertRaisesRegex(demo.DemoError, "copy_limit_exceeded"):
                demo.Copier().directory(source, self.directory / "bounded", {".py"})
        with patch.object(demo, "MAX_FILES", 0):
            with self.assertRaisesRegex(demo.DemoError, "copy_limit_exceeded"):
                demo.Copier().directory(source, self.directory / "bounded_entries", {".py"})

    def test_copy_ignores_cache_and_unapproved_suffixes(self):
        source = self.directory / "source"
        source.mkdir()
        (source / "__pycache__").mkdir()
        (source / "__pycache__/secret.py").write_text("private")
        (source / "file.py").write_text("safe")
        (source / "secret.txt").write_text("private")
        copy = self.directory / "copy"
        demo.Copier().directory(source, copy, {".py"})
        self.assertEqual([x.name for x in copy.iterdir()], ["file.py"])

    def test_prepare_tree_never_copies_source_data(self):
        project = self.directory / "project"
        project.mkdir()
        registry = demo.prepare_tree(project, include_ui=False)
        self.assertTrue(registry.is_file())
        self.assertFalse((project / "data").exists())
        self.assertFalse((project / ".git").exists())
        self.assertFalse((project / "config.yaml").exists())
        self.assertFalse((project / "web").exists())
        self.assertEqual({p.name for p in (project / "scripts").iterdir()}, set(demo._SCRIPT_NAMES))
        self.assertTrue((project / "src/clickstream/investigation/local_runtime.py").is_file())

    def test_invalid_args_fixed_diagnostics(self):
        for args in (["--input", "secret-value"], ["--port", "2"], ["--port", "secret-value"],
                     ["--check", "secret-value"]):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, str(SCRIPT), *args],
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(result.stdout)
                self.assertNotIn(b"secret-value", result.stderr)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "MCP runtime is required")
    def test_actual_loopback_child_and_ctrl_c(self):
        project = self.directory / "project"
        project.mkdir()
        registry = demo.prepare_tree(project, include_ui=False)
        static = project / "web/dist"
        static.mkdir(parents=True)
        (static / "index.html").write_text("<!doctype html><title>demo</title>")
        # Ephemeral test port; actual CLI default remains 8778.
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        snippet = (
            "from pathlib import Path; import sys; "
            "from run_local_registry_demo import serve_demo; "
            "serve_demo(Path(sys.argv[1]),Path(sys.argv[2]),int(sys.argv[3]))"
        )
        with subprocess.Popen(
            [sys.executable, "-c", snippet, str(project), str(registry), str(port)],
            env={**os.environ, "PYTHONPATH": str(ROOT / "scripts")},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
        ) as process:
            try:
                assert process.stdout is not None
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(timeout=20))
                self.assertIn(f"http://127.0.0.1:{port}".encode(), process.stdout.readline())
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    connection.request("GET", "/api/registry")
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(len(json.loads(response.read())["investigations"]), 3)
                finally:
                    connection.close()
                process.send_signal(signal.SIGINT)
                self.assertEqual(process.wait(timeout=10), 0)
                with socket.socket() as probe:
                    self.assertNotEqual(probe.connect_ex(("127.0.0.1", port)), 0)
            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                    process.wait(timeout=10)

    @unittest.skipUnless(importlib.util.find_spec("pyspark") and (
        os.environ.get("JAVA_HOME") or shutil.which("java")
    ), "PySpark and Java are required")
    def test_actual_check_only_with_import_and_source_verification(self):
        result = subprocess.run([sys.executable, str(SCRIPT), "--check-only"],
                                cwd=self.directory, capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stderr)
        summary = json.loads(result.stdout)
        self.assertEqual((summary["events"], summary["sessions"], summary["converted_sessions"]),
                         (959, 400, 28))
        self.assertEqual(summary["status"], "passed")
        self.assertEqual({item["investigation_id"]: item["delta_pp"] for item in summary["investigations"]},
                         {"week-1-vs-2": -3.0, "week-2-vs-3": 0.0, "fortnight-compare": 1.0})
        self.assertTrue(all(item["source_verified"] for item in summary["investigations"]))
        self.assertNotIn(str(self.directory).encode(), result.stdout)
        self.assertEqual(list(self.directory.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
