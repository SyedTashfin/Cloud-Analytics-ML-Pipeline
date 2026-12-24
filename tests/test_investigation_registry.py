import json
from pathlib import Path

import pytest

from clickstream.investigation.registry import (
    RegistryError, canonical_bytes, canonical_sha256, definition_contract, load_registry,
)


SYNTH = {"id": "conversion-demo", "metric": "session_conversion_daypart_v1", "source": "synthetic", "fixture_id": "v2-01", "title": "Conversion demo"}
LOCAL = {"id": "daily-check", "metric": "session_conversion_daypart_v1", "source": "local_session_features", "periods": {"before": ["2026-01-01", "2026-01-31"], "after": ["2026-02-01", "2026-02-28"]}}


def write_registry(path: Path, entries: list, version=1):
    path.write_text(json.dumps({"registry_version": version, "investigations": entries}), encoding="utf-8")
    return path


def test_normalized_definitions_and_display_title(tmp_path):
    registry = load_registry(write_registry(tmp_path / "registry.json", [SYNTH, LOCAL]))
    assert list(registry) == ["conversion-demo", "daily-check"]
    assert registry["conversion-demo"] == SYNTH
    assert definition_contract(registry["conversion-demo"]) == {k: v for k, v in SYNTH.items() if k != "title"}
    copy = definition_contract(registry["daily-check"])
    copy["periods"]["before"][0] = "changed"
    assert registry["daily-check"] == LOCAL
    assert canonical_sha256(definition_contract({**SYNTH, "title": "Unrelated"})) == canonical_sha256(definition_contract(SYNTH))


@pytest.mark.parametrize("entry", [
    {**SYNTH, "id": "Upper"}, {**SYNTH, "id": "A" * 49}, {**SYNTH, "id": "foo/bar"},
    {**SYNTH, "fixture_id": "v2-13"}, {**SYNTH, "fixture_id": "../../foo"},
    {**SYNTH, "title": "bad\nline"}, {**SYNTH, "title": "a" * 81}, {**SYNTH, "title": " "},
    {**SYNTH, "title": "\u202e"}, {**SYNTH, "title": 7}, {**SYNTH, "model": "custom"},
    {**SYNTH, "sql": "SELECT 1"}, {**SYNTH, "path": "/tmp/private"},
    {**SYNTH, "metric": "wrong"}, {**SYNTH, "source": "foreign"},
    {**LOCAL, "periods": {"before": ["2026-01-01", "2026-02-01"], "after": ["2026-02-02", "2026-02-03"]}},
    {**LOCAL, "periods": {"before": ["2026-01-01", "2026-01-02"], "after": ["2026-01-02", "2026-01-03"]}},
    {**LOCAL, "periods": {"before": ["2026-01-02", "2026-01-01"], "after": ["2026-02-01", "2026-02-02"]}},
    {**LOCAL, "periods": {"before": ["20260101", "2026-01-02"], "after": ["2026-02-01", "2026-02-02"]}},
    {**LOCAL, "periods": {"before": ["2026-02-29", "2026-03-01"], "after": ["2026-04-01", "2026-04-02"]}},
    {**LOCAL, "periods": {"before": ["2026-01-01", "2026-01-02"], "after": ["2026-02-01", "2026-02-02"], "extra": None}},
    {**LOCAL, "fixture_id": "v2-01"},
])
def test_rejects_invalid_entries(tmp_path, entry):
    with pytest.raises(RegistryError):
        load_registry(write_registry(tmp_path / "registry.json", [entry]))


@pytest.mark.parametrize("data", [
    b'{"registry_version":1,"registry_version":1,"investigations":[]}',
    b'{"registry_version":1,"investigations":[{"id":"a","id":"b"}]}',
    b'{"registry_version":NaN,"investigations":[]}', b'\xff', b'{',
])
def test_bad_json(tmp_path, data):
    path = tmp_path / "registry.json"
    path.write_bytes(data)
    with pytest.raises(RegistryError):
        load_registry(path)


def test_unique_ids_versions_and_counts(tmp_path):
    path = tmp_path / "registry.json"
    for entries, version in [([SYNTH, SYNTH], 1), ([SYNTH], True), ([SYNTH], 2), ([], 1), ([{**SYNTH, "id": f"demo-{i}"} for i in range(17)], 1)]:
        with pytest.raises(RegistryError):
            load_registry(write_registry(path, entries, version))


def test_rejects_nonregular_symlink_and_size(tmp_path):
    path = write_registry(tmp_path / "regular.json", [SYNTH])
    link = tmp_path / "link.json"
    link.symlink_to(path)
    for invalid in [link, tmp_path, tmp_path / "secret-path-not-existing"]:
        with pytest.raises(RegistryError) as error:
            load_registry(invalid)
        assert str(tmp_path) not in str(error.value)
    path.write_bytes(b" " * (32768 + 1))
    with pytest.raises(RegistryError, match="registry_file_too_large"):
        load_registry(path)


def test_canonical_json_utf8_compact_and_deterministic():
    assert canonical_bytes({"z": "é", "a": [True, 1]}) == '{"a":[true,1],"z":"é"}'.encode()
    assert canonical_sha256({"b": 1, "a": 2}) == canonical_sha256({"a": 2, "b": 1})
    with pytest.raises(RegistryError):
        canonical_bytes({"a": float("nan")})
