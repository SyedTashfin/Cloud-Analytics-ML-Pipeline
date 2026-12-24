#!/usr/bin/env python3
"""Fixed MCP child: one approved definition in, one bounded pack out."""
from __future__ import annotations

import json
import sys

from investigation_pack import ROOT, _quiet_cli, _encode, execute_registered
from clickstream.investigation.registry import definition_contract

MAX_DEFINITION_BYTES = 4096


def _unique(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError
        out[key] = value
    return out


def main() -> int:
    try:
        if len(sys.argv) != 1:
            raise ValueError
        raw = sys.stdin.buffer.read(MAX_DEFINITION_BYTES + 1)
        if len(raw) > MAX_DEFINITION_BYTES:
            raise ValueError
        definition = json.loads(raw, object_pairs_hook=_unique)
        contract = definition_contract(definition)
        if definition != contract:
            raise ValueError
        with _quiet_cli():
            encoded = _encode(execute_registered({contract["id"]: contract}, contract["id"], project_root=ROOT))
        sys.stdout.buffer.write(encoded)
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
