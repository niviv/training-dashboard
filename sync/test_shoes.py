"""Tests for shoes.py. Run: python sync/test_shoes.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import notify  # noqa: E402
import shoes  # noqa: E402

GEAR = [
    {"id": "g1", "type": "Shoes", "name": "Old", "notes": 'mine\n#shoe {"from": "2026-10-01", "km0": 100, "max": 600, "add": ["2026-12-20 07:00"]}'},
    {"id": "g2", "type": "Shoes", "name": "New", "notes": '#shoe {"from": "2026-12-10"}'},
    {"id": "g3", "type": "Shoes", "name": "Untouched", "notes": "bought in Tel Aviv"},
    {"id": "g4", "type": "Bike", "name": "Bike", "notes": '#shoe {"from": "2026-12-10"}'},
    {"id": "g5", "type": "Shoes", "name": "Broken", "notes": "#shoe {oops"},
]


class Shoes(unittest.TestCase):
    def test_read_and_count(self):
        pairs = shoes.read(GEAR)
        self.assertEqual([p["name"] for p in pairs], ["Old", "New"])
        old, new = shoes.with_km(pairs, [("2026-09-01 07:00|R", 9), ("2026-11-01 07:00|R", 10), ("2026-12-15 07:00|R", 5), ("2026-12-20 07:00|R", 8)])
        self.assertEqual((old["km"], old["runs"]), (118, 2))      # before the first pair: nobody's; 20.12 was moved by hand
        self.assertEqual((new["km"], new["max"]), (5, 700))

    def test_retired_pair_gets_no_more_runs(self):
        p = [{"id": "a", "name": "A", "from": "2026-10-01", "end": "2026-11-30", "km0": 0, "max": 700, "add": []}]
        self.assertIsNone(shoes.pair_of(p, "2026-12-01 07:00"))
        self.assertEqual(shoes.pair_of(p, "2026-11-30 07:00")["id"], "a")

    def test_two_reminders_only(self):
        d = lambda km: {"shoes": [{"id": "a", "name": "A", "km": km, "max": 700}]}
        self.assertEqual(notify.alerts(d(600), {}, "2026-12-30", {}), [])
        [(key, m)] = notify.alerts(d(640), {}, "2026-12-30", {})
        self.assertIn("מתקרבות", m["body"])
        self.assertEqual(notify.alerts(d(660), {key: 1}, "2026-12-31", {}), [])
        self.assertIn("הגיעו", notify.alerts(d(701), {key: 1}, "2027-01-20", {})[0][1]["body"])
        self.assertEqual(notify.alerts(d(720), {key: 2}, "2027-01-21", {}), [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
