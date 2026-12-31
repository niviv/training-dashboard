"""Tests for signs.py (unusual nights, rest mode, the morning log). Run: python sync/test_signs.py"""
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build  # noqa: E402
import intervals_sync  # noqa: E402
import notify  # noqa: E402
import signs  # noqa: E402

T = "2026-12-30"
D = lambda i: (datetime.fromisoformat(T) - timedelta(days=i)).date().isoformat()


def nights(**last):
    """20 usual nights (rhr 52, hrv 60, 14 breaths); last={metric: [tonight, last night, ...]} replaces the newest."""
    g = {D(i): {"rhr": 52 + i % 2, "hrv": 60 + i % 5, "sleep_resp": 14} for i in range(20)}
    for k, vals in last.items():
        for i, v in enumerate(vals):
            g[D(i)][k] = v
    return {"garmin": g, "well": {}}


class Signs(unittest.TestCase):
    def test_usual_and_single_odd_nights_are_quiet(self):
        self.assertIsNone(signs.unusual(nights(), T))
        self.assertIsNone(signs.unusual(nights(rhr=[63], hrv=[35]), T))              # one bad night
        self.assertIsNone(signs.unusual(nights(rhr=[60, 60]), T))                    # one number, two nights
        self.assertIsNone(signs.unusual(nights(rhr=[40, 40, 40], hrv=[90, 90, 90]), T))   # better than usual is not a warning

    def test_warns_after_two_or_three(self):
        two = signs.unusual(nights(rhr=[60, 60], hrv=[40, 41]), T)
        self.assertEqual((two["nights"], sorted(two["off"]), two["off"]["rhr"]), (2, ["hrv", "rhr"], [60, 53]))
        self.assertEqual(signs.unusual(nights(sleep_resp=[17, 17, 17]), T)["nights"], 3)

    def test_needs_a_week_of_history(self):
        d = nights(rhr=[60, 60, 60], hrv=[40, 40, 40])
        d["garmin"] = {k: v for k, v in d["garmin"].items() if k > D(6)}
        self.assertIsNone(signs.unusual(d, T))

    def test_log_line(self):
        self.assertEqual(signs.parse_log("רצתי טוב\n#log alc pain:knee <b> pain:x"), ["alc", "pain:knee"])
        self.assertEqual(signs.parse_log("#log"), [])
        self.assertIsNone(signs.parse_log("alc"))
        self.assertEqual(intervals_sync.well_compact({"id": T, "soreness": 2, "comments": "private words\n#log caf"}), {"sore": 2, "log": ["caf"]})

    def test_rest_mode(self):
        w = {D(3): {"log": ["sick", "rest"]}, D(1): {"log": ["rest"]}}
        self.assertEqual(signs.resting({"well": w}, T), D(3))
        self.assertIsNone(signs.resting({"well": {**w, D(0): {"log": []}}}, T))
        self.assertIsNone(signs.resting({"well": {D(20): {"log": ["rest"]}}}, T))    # forgotten: ends by itself

    def test_rest_mode_stops_suggestions_and_warnings(self):
        data = {"acts": {}, "readiness": {T: {"score": 90, "band": "high", "factors": {"load": {"acwr": 1.8}, "sleep": {}}}},
                "rest": D(1), "signs": {"nights": 3, "off": {"rhr": [60, 52]}}, "events": [], "well": {}, "plan": {}}
        build.plan_today(data, T, 8, {"sources": {"intervals": {"ok": True}}}, lambda *a: self.fail("must not post"))
        self.assertEqual(data["plan"][T]["kind"], "rest")
        self.assertEqual(notify.alerts(data, {}, T, {}), [])
        data["rest"] = None
        self.assertEqual([k for k, _ in notify.alerts(data, {}, T, {})], ["alert_load", "alert_signs"])
        self.assertEqual([k for k, _ in notify.alerts(data, {"alert_signs": D(2), "alert_load": T}, T, {})], [])   # not every day
        build.plan_today(data, T, 8, {"sources": {"intervals": {"ok": True}}}, lambda *a: 1)
        self.assertEqual(data["plan"][T]["kind"], "easy")                             # readiness 90, but the nights are unusual


if __name__ == "__main__":
    unittest.main(verbosity=1)
