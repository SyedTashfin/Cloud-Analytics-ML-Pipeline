#!/usr/bin/env python3
"""Fixed child: one bounded definition list, one complete bundle, no partial output."""
from __future__ import annotations

import json
import sys

from investigation_pack import ROOT, _quiet_cli, _spark_session, _unique_object, _reject_constant
from investigation_batch import _encode
from clickstream.investigation.batch import normalize_registry, run_batch
from clickstream.investigation.registry import MAX_REGISTRY_BYTES


def main() -> int:
    try:
        if len(sys.argv) != 1:
            raise ValueError
        raw = sys.stdin.buffer.read(MAX_REGISTRY_BYTES + 1)
        if len(raw) > MAX_REGISTRY_BYTES:
            raise ValueError
        entries = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        if type(entries) is not list:
            raise ValueError
        registry = {entry["id"]: entry for entry in entries}
        if len(registry) != len(entries) or normalize_registry(registry) != registry:
            raise ValueError
        first = next((d for d in entries if d["source"] == "local_session_features"), entries[0])
        with _quiet_cli(), _spark_session(first) as spark:
            bundle = run_batch(registry, project_root=ROOT, spark=spark)
            encoded = _encode(bundle)
        sys.stdout.buffer.write(encoded)
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
