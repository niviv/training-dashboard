"""Tests for readiness.py on synthetic days. Run: python sync/test_readiness.py"""
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import readiness as R  # noqa: E402

D = date(2026, 12, 19)
ds = lambda i: (D - timedelta(days=i)).isoformat()


def base(hrv_today=60, sleep_score=82, stress=25, atl=40, ctl=40):
    g, w = {}, {}
    for i in range(0, 31):
        g[ds(i)] = {"hrv": 60 + (i % 3) - 1, "sleep_h": 7.6, "stress": stress, "sleep_need_min": 480}
        w[ds(i)] = {"ctl": ctl, "atl": atl}
    g[ds(0)].update({"hrv": hrv_today, "sleep_score": sleep_score})
    return {"garmin": g, "well": w, "acts": {}}


def run_row(day, hh, minutes, load):
    return f"{day} {hh}|R||int|Run|{minutes}|10|50|{load}|160|5:00|||||||||"


class Readiness(unittest.TestCase):
    def test_good_day_is_high(self):
        r = R.compute(base(), ds(0))
        self.assertGreaterEqual(r["score"], 75)
        self.assertIn(r["band"], ("high", "prime"))
        self.assertEqual(set(r["factors"]), {"sleep", "hrv", "load", "sleep_hist", "stress"})  # no workouts: no recovery

    def test_low_hrv_limits_score(self):
        good = R.compute(base(), ds(0))["score"]
        low = R.compute(base(hrv_today=48), ds(0))
        self.assertLess(low["score"], good - 15)
        self.assertEqual(low["limiter"], "hrv")

    def test_hard_workout_last_evening(self):
        data = base()
        data["acts"] = {"k": run_row(ds(1), "18:00", 60, 180)}
        r = R.compute(data, ds(0))
        self.assertLess(r["factors"]["recovery"]["v"], 50)
        self.assertGreater(r["factors"]["recovery"]["hours"], 20)
        self.assertLess(r["score"], R.compute(base(), ds(0))["score"])

    def test_old_workout_fully_recovered(self):
        data = base()
        data["acts"] = {"k": run_row(ds(5), "18:00", 60, 180)}
        self.assertEqual(R.compute(data, ds(0))["factors"]["recovery"]["v"], 100)

    def test_load_spike(self):
        r = R.compute(base(atl=70, ctl=40), ds(0))
        self.assertEqual(r["factors"]["load"]["acwr"], 1.75)
        self.assertLess(r["factors"]["load"]["v"], 40)

    def test_new_watch_is_not_a_load_spike(self):
        """Steady training for 18 days: raw ATL/CTL is ~2.5 only because CTL has not caught up yet."""
        import math
        n, load = 18, 40
        data = base(atl=load * (1 - math.exp(-n / 7)), ctl=load * (1 - math.exp(-n / 42)))
        self.assertGreater(data["well"][ds(0)]["atl"] / data["well"][ds(0)]["ctl"], 2)
        data["acts"] = {f"k{i}": run_row(ds(i), "07:00", 40, load) for i in range(1, n)}
        f = R.compute(data, ds(0))["factors"]["load"]
        self.assertAlmostEqual(f["acwr"], 1.0, delta=0.02)
        self.assertEqual((f["v"], f["hist"]), (100, 18))

    def test_first_two_weeks_have_no_load_factor(self):
        data = base(atl=20, ctl=9)
        data["acts"] = {"k": run_row(ds(6), "07:00", 40, 40)}
        self.assertNotIn("load", R.compute(data, ds(0))["factors"])

    def test_new_athlete_has_no_load_factor(self):
        r = R.compute(base(atl=8, ctl=3), ds(0))
        self.assertNotIn("load", r["factors"])

    def test_too_little_data(self):
        self.assertIsNone(R.compute({"garmin": {ds(0): {"sleep_score": 80}}, "well": {}, "acts": {}}, ds(0)))

    def test_hrv_status_fallback_without_baseline(self):
        data = {"garmin": {ds(0): {"hrv": 55, "hrv_status": "UNBALANCED", "sleep_score": 80}}, "well": {}, "acts": {}}
        r = R.compute(data, ds(0))
        self.assertEqual(r["factors"]["hrv"]["v"], 55)

    def test_bands(self):
        self.assertEqual([R.band(s) for s in (100, 95, 80, 60, 30, 5)], ["prime", "prime", "high", "moderate", "low", "poor"])

    def test_range_is_deterministic(self):
        data = base()
        a = R.compute_range(data, ds(0), days=5)
        b = R.compute_range(data, ds(0), days=5)
        self.assertEqual(a, b)
        self.assertEqual(len(a), 5)


if __name__ == "__main__":
    unittest.main(verbosity=1)
