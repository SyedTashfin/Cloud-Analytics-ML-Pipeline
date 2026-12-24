"""All-or-nothing bounded operator batch of independent canonical evidence packs."""
from __future__ import annotations

from pathlib import Path

from . import packs
from .registry import (
    MAX_INVESTIGATIONS, canonical_bytes, canonical_sha256, definition_contract,
)

MAX_BUNDLE_BYTES = 256 * 1024
MAX_BATCH_ROWS = 160_000


class BatchError(ValueError):
    """Fixed safe failure code."""


def normalize_registry(registry: dict) -> dict:
    try:
        if type(registry) is not dict or not 1 <= len(registry) <= MAX_INVESTIGATIONS:
            raise ValueError
        definitions = {}
        for key, entry in registry.items():
            contract = definition_contract(entry)
            if key != contract["id"]:
                raise ValueError
            definitions[key] = contract
        return definitions
    except Exception:
        raise BatchError("registry_refused") from None


def _hashes(registry: dict) -> list:
    return [{"id": key, "definition_sha256": canonical_sha256(value)}
            for key, value in registry.items()]


def _digest(bundle: dict) -> str:
    return canonical_sha256({k: v for k, v in bundle.items() if k != "bundle_sha256"})


def verify_bundle(bundle: dict, *, expected_bundle_sha256: str | None = None,
                  registry: dict | None = None) -> dict:
    """Verify each pack, ordered coverage, content hash and optional registry."""
    try:
        if (type(bundle) is not dict or set(bundle) != {
            "schema_version", "registry_definition_hashes", "packs", "bundle_sha256"
        } or type(bundle["schema_version"]) is not int or bundle["schema_version"] != 1
                or len(canonical_bytes(bundle)) + 1 > MAX_BUNDLE_BYTES
                or bundle["bundle_sha256"] != _digest(bundle)):
            raise BatchError("invalid_bundle")
        if expected_bundle_sha256 is not None and bundle["bundle_sha256"] != expected_bundle_sha256:
            raise BatchError("expected_digest_mismatch")
        items, hashes = bundle["packs"], bundle["registry_definition_hashes"]
        if (type(items) is not list or type(hashes) is not list
                or not 1 <= len(items) <= MAX_INVESTIGATIONS or len(items) != len(hashes)):
            raise BatchError("invalid_bundle")
        definitions = {}
        total = 0
        for pack in items:
            packs.verify_pack(pack)
            definition = pack["definition"]
            key = definition["id"]
            if key in definitions:
                raise BatchError("duplicate_investigation")
            definitions[key] = definition
            total += pack["snapshot"]["row_count"]
        if total > MAX_BATCH_ROWS or hashes != _hashes(definitions):
            raise BatchError("invalid_bundle")
        if registry is not None and hashes != _hashes(normalize_registry(registry)):
            raise BatchError("registry_mismatch")
        return {"valid": True, "verification": "offline", "bundle_sha256": bundle["bundle_sha256"]}
    except BatchError:
        raise
    except Exception:
        raise BatchError("invalid_bundle") from None


def run_batch(registry: dict, *, project_root: Path, spark=None) -> dict:
    """Run every definition, including valid abstentions, with no partial result.

    Metadata checks are bounded change detection, not a filesystem transaction.
    The operator must keep the source immutable throughout the entire batch.
    """
    definitions = normalize_registry(registry)
    try:
        has_local = any(d["source"] == "local_session_features" for d in definitions.values())
        if has_local and spark is None:
            raise BatchError("local_spark_required")
        snapshot = packs._metadata_snapshot(project_root) if has_local else None

        def guard():
            if has_local and snapshot != packs._metadata_snapshot(project_root):
                raise BatchError("batch_source_changed")

        items = []
        total = 0
        for definition in definitions.values():
            if definition["source"] == "local_session_features":
                guard()
            pack = packs.build_pack(definition, project_root=project_root, spark=spark)
            packs.verify_pack(pack)
            total += pack["snapshot"]["row_count"]
            if total > MAX_BATCH_ROWS:
                raise BatchError("batch_row_limit")
            items.append(pack)
        guard()
        bundle = {"schema_version": 1, "registry_definition_hashes": _hashes(definitions), "packs": items}
        bundle["bundle_sha256"] = _digest(bundle)
        verify_bundle(bundle, registry=definitions)
        return bundle
    except BatchError:
        raise
    except Exception:
        raise BatchError("batch_refused") from None


def verify_bundle_source(bundle: dict, registry: dict, *, project_root: Path, spark=None) -> dict:
    """Recompute all definitions against current operator-selected sources."""
    verify_bundle(bundle, registry=registry)
    actual = run_batch(registry, project_root=project_root, spark=spark)
    if actual["bundle_sha256"] != bundle["bundle_sha256"]:
        raise BatchError("source_mismatch")
    return {"valid": True, "verification": "source", "bundle_sha256": bundle["bundle_sha256"]}
