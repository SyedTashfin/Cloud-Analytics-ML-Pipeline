#!/usr/bin/env python3
"""Generate public JSON Schema artifacts from the actual MCP shape contract."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from serve_investigation_mcp import _PACK_SCHEMA  # noqa: E402
from clickstream.investigation.registry import (  # noqa: E402
    DATE_PATTERN, FIXTURE_IDS, ID_PATTERN, MAX_INVESTIGATIONS, METRIC,
)


def schemas() -> dict:
    pack = deepcopy(_PACK_SCHEMA)
    # Share the exact definition shape used by MCP. Only add the optional
    # operator display label, omitted from canonical evidence definitions.
    definition = deepcopy(pack["properties"]["definition"])
    for variant in definition["oneOf"]:
        properties = variant["properties"]
        properties["title"] = {"type": "string", "minLength": 1, "maxLength": 80}
        properties["id"] = {"type": "string", "pattern": "^" + ID_PATTERN.pattern + "$"}
        properties["metric"] = {"const": METRIC}
        if "fixture_id" in properties:
            properties["fixture_id"] = {"enum": sorted(FIXTURE_IDS)}
        else:
            for window in properties["periods"]["properties"].values():
                window["items"] = {"type": "string", "pattern": "^" + DATE_PATTERN.pattern + "$"}
    registry = {
        "$schema": pack["$schema"],
        "title": "Operator investigation registry v1",
        "description": (
            "Structural preflight only. The runtime loader also enforces printable nonblank "
            "titles, exact calendar dates, chronological disjoint windows of at most 31 days, "
            "unique investigation IDs, integer version, bounded UTF-8 input and regular files."
        ),
        "type": "object",
        "required": ["registry_version", "investigations"],
        "additionalProperties": False,
        "properties": {
            "registry_version": {"const": 1},
            "investigations": {
                "type": "array", "minItems": 1, "maxItems": MAX_INVESTIGATIONS,
                "uniqueItems": True, "items": definition,
            },
        },
    }
    pack["title"] = "Conversion evidence pack v1"
    pack["description"] = (
        "MCP output shape, not independent arithmetic, claim completeness, content digest "
        "or source authenticity verification. Use verify_pack or the operator verification CLI."
    )
    return {"evidence-pack.v1.json": pack, "investigation-registry.v1.json": registry}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="fail if tracked artifacts differ")
    args = parser.parse_args(argv)
    for name, schema in schemas().items():
        Draft202012Validator.check_schema(schema)
        data = json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        path = ROOT / "schemas" / name
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != data:
                print(f"stale schema: {name}", file=sys.stderr)
                return 1
        else:
            path.parent.mkdir(exist_ok=True)
            path.write_text(data, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
