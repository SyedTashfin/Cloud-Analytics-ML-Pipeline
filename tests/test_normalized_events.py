"""Independent contract tests for the normalized event import."""
import hashlib
from datetime import date

import pytest

from clickstream.investigation.normalized_events import (
    NormalizedInputError,
    read_normalized_events,
)

HEADER = "session_id,event_timestamp_utc,event_name\n"


def make_input(tmp_path, text, name="events.csv"):
    path = tmp_path / name
    path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
    return path


def test_cross_midnight_repeated_purchases_zero_purchase_and_stable_projection(tmp_path):
    # Independent hand arithmetic: session A starts Jan 1 23:59 UTC and
    # converts twice on Jan 2; session C starts at the same hour, no purchase;
    # session B has one fractional timestamp and converts once.
    data = [
        "private-session-A,2027-01-02T00:02:00Z,purchase",
        "private-session-B,2027-01-02T07:01:01.123456Z,purchase",
        "private-session-A,2027-01-01T23:59:00Z,other",
        "private-session-A,2027-01-02T00:02:00Z,purchase",
        "private-session-C,2027-01-01T23:59:59Z,other",
    ]
    content = HEADER + "\n".join(data) + "\n"
    result = read_normalized_events(make_input(tmp_path, content))
    assert result["rows"] == [
        ("import-session-00001", date(2027, 1, 1), 23, 0, 0),
        ("import-session-00002", date(2027, 1, 1), 23, 1, 2),
        ("import-session-00003", date(2027, 1, 2), 7, 1, 1),
    ]
    assert result["event_count"] == 5
    assert result["session_count"] == 3
    assert result["converted_sessions"] == 2
    assert result["input_sha256"] == hashlib.sha256(content.encode()).hexdigest()
    reverse = read_normalized_events(make_input(tmp_path, HEADER + "\n".join(reversed(data)) + "\n", "reordered.csv"))
    assert reverse["input_sha256"] != result["input_sha256"]
    assert reverse["projection_sha256"] == result["projection_sha256"]
    assert reverse["rows"] == result["rows"]
    assert "private-session" not in repr(result)


@pytest.mark.parametrize(("content", "error"), [
    ("event_timestamp_utc,session_id,event_name\n", "invalid_header"),
    ("\ufeff" + HEADER, "invalid_header"),
    (HEADER, "no_events"),
    (HEADER + "\n", "invalid_row"),
    (HEADER + HEADER, "invalid_row"),
    (HEADER + "secret,2027-01-01T12:00:00Z,purchase,extra\n", "invalid_row"),
    (HEADER + 'secret,2027-01-01T12:00:00Z,"purchase\n', "invalid_row"),
    (HEADER + "secret@example.com,2027-01-01T12:00:00Z,other\n", "invalid_session_id"),
    (HEADER + "secret id,2027-01-01T12:00:00Z,other\n", "invalid_session_id"),
    (HEADER + "secret,2027-01-01T12:00:00+00:00,other\n", "invalid_timestamp"),
    (HEADER + "secret,2027-02-30T12:00:00Z,other\n", "invalid_timestamp"),
    (HEADER + "secret,2027-01-01T12:00:00.1234567Z,other\n", "invalid_timestamp"),
    (HEADER + "secret,2027-01-01T24:00:00Z,other\n", "invalid_timestamp"),
    (HEADER + "secret,2027-01-01T12:00:00Z,Purchase\n", "invalid_event_name"),
    (HEADER + "secret,2027-01-01T12:00:00Z,view\n", "invalid_event_name"),
    (HEADER.encode() + b"\xff", "invalid_utf8"),
])
def test_strict_safe_errors(tmp_path, content, error):
    with pytest.raises(NormalizedInputError) as caught:
        read_normalized_events(make_input(tmp_path, content, "private-secret.csv"))
    assert caught.value.code == error
    assert str(caught.value) == error
    assert "secret" not in repr(caught.value)


def test_bounds(tmp_path):
    content = HEADER + "a,2027-01-01T12:00:00Z,other\nb,2027-01-01T12:00:00Z,purchase\n"
    path = make_input(tmp_path, content)
    assert read_normalized_events(path, max_bytes=len(content), max_events=2, max_sessions=2)["event_count"] == 2
    for limit, error in [
        ({"max_bytes": len(content) - 1}, "input_too_large"),
        ({"max_events": 1}, "too_many_events"),
        ({"max_sessions": 1}, "too_many_sessions"),
        ({"max_bytes": False}, "invalid_limits"),
    ]:
        with pytest.raises(NormalizedInputError, match=f"^{error}$"):
            read_normalized_events(path, **limit)


def test_path_rejection_and_changed_input(tmp_path, monkeypatch):
    import os

    path = make_input(tmp_path, HEADER + "a,2027-01-01T12:00:00Z,other\n")
    link = tmp_path / "secret-link"
    link.symlink_to(path)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    for target in [link, tmp_path, fifo]:
        with pytest.raises(NormalizedInputError, match="^input_not_regular$"):
            read_normalized_events(target)
    with pytest.raises(NormalizedInputError, match="^input_unavailable$"):
        read_normalized_events(tmp_path / "secret-missing")
    read = os.read
    modified = False

    def change_file(fd, n):
        nonlocal modified
        result = read(fd, n)
        if not modified:
            modified = True
            with path.open("ab") as stream:
                stream.write(b"changed")
        return result

    monkeypatch.setattr(os, "read", change_file)
    with pytest.raises(NormalizedInputError, match="^input_changed$"):
        read_normalized_events(path)
