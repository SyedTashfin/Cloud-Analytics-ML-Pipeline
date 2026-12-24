"""Small independent checks for the fixed exploratory scale fixture and oracle."""
from collections import defaultdict
import csv
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from run_normalized_scale_study import (  # noqa: E402
    OVER_CAP, VOLUMES, StudyError, counts, fixture_bytes, golden,
)
from clickstream.investigation.normalized_events import (  # noqa: E402
    NormalizedInputError, read_normalized_events,
)


class ScaleFixtureTests(unittest.TestCase):
    def test_exact_closed_form_counts_and_deterministic_generation(self):
        for size in VOLUMES:
            with self.subTest(sessions=size):
                data = fixture_bytes(size)
                self.assertEqual(hashlib.sha256(data).digest(),
                                 hashlib.sha256(fixture_bytes(size)).digest())
                sessions = defaultdict(list)
                for row in csv.DictReader(io.StringIO(data.decode())):
                    sessions[row["session_id"]].append((row["event_timestamp_utc"],
                                                        row["event_name"]))
                self.assertEqual(len(sessions), size)
                buckets = defaultdict(lambda: [0, 0])
                for events in sessions.values():
                    self.assertIn(len(events), (2, 3))
                    start = min(timestamp for timestamp, _ in events)
                    period = "before" if start.startswith("2027-01-04") else "after"
                    cohort = "am" if int(start[11:13]) < 12 else "pm"
                    group = buckets[period, cohort]
                    group[0] += any(name == "purchase" for _, name in events)
                    group[1] += 1
                expected = counts(size)
                for period in ("before", "after"):
                    for cohort in ("am", "pm"):
                        self.assertEqual(tuple(buckets[period, cohort]), expected[period][cohort])
                gold = golden(size)
                self.assertAlmostEqual(gold["before"]["rate"], 0.08)
                self.assertAlmostEqual(gold["after"]["rate"], 0.05)
                self.assertEqual(gold["delta_pp"], gold["within_pp"] + gold["mix_pp"])
                self.assertEqual(len(data.splitlines()) - 1,
                                 size * 2 + size * 13 // 200)

    def test_over_cap_fixture_rejected_by_real_parser(self):
        data = fixture_bytes(OVER_CAP)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scale.csv"
            path.write_bytes(data)
            with self.assertRaisesRegex(NormalizedInputError, "too_many_sessions"):
                read_normalized_events(path)
        # Exactly one new two-event complete session, not malformed input.
        self.assertEqual(len(data.splitlines()) - len(fixture_bytes(10000).splitlines()), 2)

    def test_volume_allowlist(self):
        for bad in (0, True, 400.0, 399, 10002, "400"):
            with self.subTest(value=bad):
                with self.assertRaisesRegex(StudyError, "invalid_volume"):
                    fixture_bytes(bad)


if __name__ == "__main__":
    unittest.main()
