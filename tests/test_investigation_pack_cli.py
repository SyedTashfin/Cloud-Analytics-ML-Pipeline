"""Contract tests at the actual deterministic CLI boundary."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "investigation_pack.py"
spec = importlib.util.spec_from_file_location("investigation_pack_cli", SCRIPT)
assert spec is not None and spec.loader is not None
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


class PackCliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.registry = self.directory / "registry.json"
        self.registry.write_text(json.dumps({
            "registry_version": 1,
            "investigations": [
                {"id": "test-pack", "metric": "session_conversion_daypart_v1",
                 "source": "synthetic", "fixture_id": "v2-01", "title": "not for export"},
                {"id": "test-abstain", "metric": "session_conversion_daypart_v1",
                 "source": "synthetic", "fixture_id": "v2-09"},
            ],
        }))

    def command(self, *args: object) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *(str(arg) for arg in args)],
            cwd=self.directory, capture_output=True, timeout=30, check=False,
        )

    def assert_ok(self, completed: subprocess.CompletedProcess) -> dict:
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, b"")
        self.assertLessEqual(len(completed.stdout), cli.MAX_PACK_BYTES)
        return json.loads(completed.stdout)

    def assert_refused(self, completed: subprocess.CompletedProcess) -> dict:
        self.assertNotEqual(completed.returncode, 0)
        self.assertEqual(completed.stdout, b"")
        self.assertNotIn(str(self.directory).encode(), completed.stderr)
        self.assertNotIn(b"secret-value", completed.stderr)
        return json.loads(completed.stderr)

    def test_list_and_repeatable_run_from_unrelated_cwd(self) -> None:
        listing = self.assert_ok(self.command("list", "--registry", self.registry))
        self.assertEqual([x["id"] for x in listing["investigations"]],
                         ["test-abstain", "test-pack"])
        self.assertNotIn("not for export", str(listing))
        args = ("run", "--registry", self.registry, "--investigation", "test-pack")
        first, second = self.command(*args), self.command(*args)
        payload = self.assert_ok(first)
        self.assert_ok(second)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["result"]["status"], "verified")
        self.assertNotIn("title", payload["definition"])
        self.assertEqual(payload["definition"]["id"], "test-pack")

    def test_abstained_pack_is_valid_not_a_verified_investigation(self) -> None:
        exported = self.directory / "abstained.json"
        payload = self.assert_ok(self.command(
            "run", "--registry", self.registry,
            "--investigation", "test-abstain", "--export", exported,
        ))
        self.assertEqual(payload["result"]["status"], "abstained")
        checked = self.assert_ok(self.command("verify", exported))
        self.assertTrue(checked["valid"])

    def test_secure_export_no_overwrite_and_verify(self) -> None:
        exported = self.directory / "artifact.json"
        args = ("run", "--registry", self.registry, "--investigation", "test-pack",
                "--export", exported)
        run = self.command(*args)
        payload = self.assert_ok(run)
        self.assertEqual(run.stdout, exported.read_bytes())
        self.assertEqual(stat.S_IMODE(exported.stat().st_mode), 0o600)
        self.assert_refused(self.command(*args))
        self.assertEqual(run.stdout, exported.read_bytes())
        report = self.assert_ok(self.command("verify", exported))
        self.assertEqual(report["verification"], "offline")
        self.assertFalse(report["expected_digest_matched"])
        self.assertIn("not_authorship_or_source_authenticity", report["integrity_scope"])
        trusted = self.assert_ok(self.command("verify", exported, "--expected-sha256",
                                             payload["pack_sha256"]))
        self.assertTrue(trusted["expected_digest_matched"])
        checked = self.assert_ok(self.command("verify", exported, "--check-source",
                                              "--registry", self.registry))
        self.assertEqual(checked["source_verification"]["verification"], "source")
        self.assertFalse(list(self.directory.glob(".evidence-pack-*")))

    def test_mutation_and_wrong_expected_digest_refused(self) -> None:
        exported = self.directory / "artifact.json"
        self.assert_ok(self.command("run", "--registry", self.registry,
                                    "--investigation", "test-pack", "--export", exported))
        self.assert_refused(self.command("verify", exported, "--expected-sha256", "0" * 64))
        payload = json.loads(exported.read_text())
        payload["snapshot"]["row_count"] += 1
        exported.write_text(json.dumps(payload))
        self.assert_refused(self.command("verify", exported))

    def test_symlink_inputs_and_destinations(self) -> None:
        target = self.directory / "secret-value.json"
        target.write_text("unchanged")
        symlink = self.directory / "link.json"
        symlink.symlink_to(target)
        self.assert_refused(self.command("verify", symlink))
        self.assert_refused(self.command("run", "--registry", self.registry,
                                         "--investigation", "test-pack", "--export", symlink))
        self.assertEqual(target.read_text(), "unchanged")
        self.assertTrue(symlink.is_symlink())
        link_dir = self.directory / "linked-directory"
        link_dir.symlink_to(self.directory, target_is_directory=True)
        self.assert_refused(self.command("run", "--registry", self.registry,
                                         "--investigation", "test-pack", "--export",
                                         link_dir / "new.json"))
        self.assertFalse((self.directory / "new.json").exists())

    def test_invalid_args_and_inputs_do_not_leak(self) -> None:
        for args in (
            ("secret-value",),
            ("run", "--registry", self.registry, "--investigation", "secret-value"),
            ("run", "--registry", self.registry, "--investigation", "test-pack", "--sql", "secret-value"),
            ("run", "--registry", self.registry, "--investigation", "test-pack", "--model", "secret-value"),
            ("verify", self.registry, "--expected-sha256", "secret-value"),
            ("verify", self.registry, "--check-source"),
            ("verify", self.registry, "--registry", self.registry),
            ("verify", self.directory / "secret-value"),
            ("list", "--reg", self.registry),
        ):
            with self.subTest(args=args):
                self.assert_refused(self.command(*args))
        self.registry.write_text('{"secret-value": "invalid"}')
        self.assert_refused(self.command("list", "--registry", self.registry))

    def test_strict_json_and_size_limit(self) -> None:
        path = self.directory / "bad.json"
        for content in (
            b'{"a":1,"a":2}', b'{"x":{"a":1,"a":2}}', b'{"a":NaN}',
            b'{"a":1e9999}', b'{"a":"\\ud800"}', b'{}\xff', b'[]',
            b' ' * (cli.MAX_PACK_BYTES + 1),
        ):
            with self.subTest(content=content[:20]):
                path.write_bytes(content)
                self.assert_refused(self.command("verify", path))
        fifo = self.directory / "fifo"
        os.mkfifo(fifo)
        self.assert_refused(self.command("verify", fifo))
        self.assert_refused(self.command("verify", self.directory))

    def test_failed_atomic_publication_cleans_temp(self) -> None:
        output = self.directory / "output.json"
        for operation in ("fsync", "link"):
            with self.subTest(operation=operation):
                with patch.object(cli.os, operation, side_effect=OSError("secret-value")):
                    with self.assertRaisesRegex(cli.PackCliError, "^export_unavailable$"):
                        cli.export_pack(output, b'{}\n')
                self.assertFalse(output.exists())
                self.assertFalse(list(self.directory.glob(".evidence-pack-*")))

    def test_source_registration_required(self) -> None:
        exported = self.directory / "artifact.json"
        self.assert_ok(self.command("run", "--registry", self.registry,
                                    "--investigation", "test-pack", "--export", exported))
        altered = json.loads(self.registry.read_text())
        altered["investigations"][0]["fixture_id"] = "v2-02"
        self.registry.write_text(json.dumps(altered))
        self.assert_refused(self.command("verify", exported, "--check-source",
                                         "--registry", self.registry))


if __name__ == "__main__":
    unittest.main()
