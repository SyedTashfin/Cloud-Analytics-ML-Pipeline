"""Public JSON Schema projection and runtime-verifier separation."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

pytest.importorskip("mcp")
pytest.importorskip("jsonschema")
from jsonschema import Draft202012Validator  # noqa: E402

from clickstream.investigation import packs  # noqa: E402
from clickstream.investigation.registry import (  # noqa: E402
    FIXTURE_IDS, METRIC, RegistryError, canonical_sha256, load_registry,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from serve_investigation_mcp import _PACK_SCHEMA  # noqa: E402


def schema(name):
    value = json.loads((ROOT / "schemas" / name).read_text())
    Draft202012Validator.check_schema(value)
    return value


def definition(fixture="v2-02"):
    return {"id": "test", "source": "synthetic", "fixture_id": fixture, "metric": METRIC}


def test_generated_artifacts_match_live_contract():
    subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_investigation_schemas.py"), "--check"],
                   check=True)
    pack = schema("evidence-pack.v1.json")
    pack.pop("title")
    pack.pop("description")
    assert pack == _PACK_SCHEMA


@pytest.mark.parametrize("fixture", sorted(FIXTURE_IDS))
def test_every_frozen_pack_matches_public_schema(fixture):
    pack = packs.build_pack(definition(fixture), project_root=ROOT)
    validator = Draft202012Validator(schema("evidence-pack.v1.json"))
    validator.validate(pack)
    assert packs.verify_pack(pack)["valid"]


@pytest.mark.parametrize("mutation", [
    lambda p: p.update(extra="anything"),
    lambda p: p["definition"].update(path="/private"),
    lambda p: p["definition"].update(title="display only"),
    lambda p: p["snapshot"].update(rows=[]),
    lambda p: p["result"].update(prompt="instructions"),
    lambda p: p["result"]["evidence"][0].update(session_id="private"),
    lambda p: p["result"]["evidence"].append({}),
    lambda p: p["result"]["claims"][0].update(extra=True),
    lambda p: p["calculation"]["source_hashes"].update({"extra.py": "f" * 64}),
])
def test_pack_schema_rejects_forbidden_shape(mutation):
    pack = packs.build_pack(definition(), project_root=ROOT)
    mutation(pack)
    assert not Draft202012Validator(schema("evidence-pack.v1.json")).is_valid(pack)


def test_schema_does_not_replace_arithmetic_verifier():
    pack = packs.build_pack(definition(), project_root=ROOT)
    pack["result"]["evidence"][1]["delta_pp"] = 1.23456789
    pack["pack_sha256"] = canonical_sha256({k: v for k, v in pack.items() if k != "pack_sha256"})
    assert Draft202012Validator(schema("evidence-pack.v1.json")).is_valid(pack)
    with pytest.raises(packs.PackError):
        packs.verify_pack(pack)


def _registry():
    return {"registry_version": 1, "investigations": [
        {**definition(), "title": "Synthetic comparison"},
        {"id": "local", "metric": METRIC, "source": "local_session_features",
         "periods": {"before": ["2026-01-01", "2026-01-03"], "after": ["2026-02-01", "2026-02-03"]}},
    ]}


def test_registry_shape_matches_operator_loader(tmp_path):
    registry = _registry()
    Draft202012Validator(schema("investigation-registry.v1.json")).validate(registry)
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(registry))
    assert list(load_registry(path)) == ["test", "local"]


@pytest.mark.parametrize("mutation", [
    lambda r: r.update(extra=True),
    lambda r: r.update(investigations=[]),
    lambda r: r["investigations"][0].update(path="/private"),
    lambda r: r["investigations"][0].update(fixture_id="unknown"),
    lambda r: r["investigations"][0].update(metric="other"),
    lambda r: r["investigations"][1].update(sql="SELECT"),
    lambda r: r["investigations"][1]["periods"].update(extra=[]),
    lambda r: r["investigations"][1]["periods"].update(after=["2026-01-01"]),
    lambda r: r["investigations"][0].update(title="x" * 81),
])
def test_registry_rejects_forbidden_shape(mutation):
    registry = _registry()
    mutation(registry)
    assert not Draft202012Validator(schema("investigation-registry.v1.json")).is_valid(registry)


@pytest.mark.parametrize("mutation", [
    lambda r: r["investigations"][1].update(id="test"),
    lambda r: r["investigations"][1]["periods"].update(before=["2026-02-30", "2026-03-01"]),
    lambda r: r["investigations"][0].update(title="   "),
])
def test_registry_semantic_limits_remain_in_loader(tmp_path, mutation):
    registry = deepcopy(_registry())
    mutation(registry)
    assert Draft202012Validator(schema("investigation-registry.v1.json")).is_valid(registry)
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(registry))
    with pytest.raises(RegistryError):
        load_registry(path)
