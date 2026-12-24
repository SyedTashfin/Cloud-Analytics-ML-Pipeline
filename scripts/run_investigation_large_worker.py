#!/usr/bin/env python3
"""Fixed local child for experimental larger evidence. No arbitrary arguments."""
from __future__ import annotations

import sys

from investigation_pack import ROOT, _quiet_cli, _spark_session
from investigation_large import _encode, _local_definition, _parse

MAX_DEFINITION_BYTES = 4096


def main() -> int:
    try:
        if len(sys.argv) != 1:
            raise ValueError
        raw = sys.stdin.buffer.read(MAX_DEFINITION_BYTES + 1)
        if len(raw) > MAX_DEFINITION_BYTES:
            raise ValueError
        definition = _parse(raw)
        contract = _local_definition(definition)
        if definition != contract:
            raise ValueError
        from clickstream.investigation.large_packs import build_large_pack
        with _quiet_cli(), _spark_session(contract) as spark:
            encoded = _encode(build_large_pack(contract, project_root=ROOT, spark=spark))
        sys.stdout.buffer.write(encoded)
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
