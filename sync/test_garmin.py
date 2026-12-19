"""Tests for garmin_sync.py and its build integration, on fake responses. Run: python sync/test_garmin.py"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build  # noqa: E402
import crypto_box  # noqa: E402
import garmin_sync as g  # noqa: E402

TODAY = date.today().isoformat()
YDAY = (date.today() - timedelta(days=1)).isoformat()


def fake_getter(path, params):
    if "dailysummaries" in path:
        # shape seen on a live response
        return [{"calendarDate": TODAY, "calories": {"burnedTotal": 2650.0, "burnedActive": 800.0, "burnedResting": 1850.0},
                 "movement": {"steps": {"value": 12034}}, "heartRate": {"restingValue": 47}, "stress": {"avgLevel": 28},
                 "bodyBattery": {"maxValue": 88, "minValue": 21, "latestValue": 64}, "respiration": {"avgValue": 14.2}}]
    if "dailySleepSummariesByDate" in path:
        return {"sleepSummaries": [{"calendarDate": TODAY, "sleepTimeSeconds": 26640, "deepSleepSeconds": 5400,
                                    "remSleepSeconds": 6300, "lightSleepSeconds": 14940, "awakeSleepSeconds": -1,
                                    "sleepScores": {"overall": {"value": 84}}}]}
    if "/hrv-service/" in path:
        return {"hrvSummaries": [{"calendarDate": TODAY, "lastNightAvg": 63, "weeklyAvg": 59, "status": "BALANCED"},
                                 {"calendarDate": YDAY, "lastNightAvg": 57, "weeklyAvg": 58, "status": "BALANCED"}]}
    if "bodyBattery" in path:
        return [{"date": TODAY, "highestValue": 90, "lowestValue": 20}]
    if "stress" in path:
        return [{"calendarDate": YDAY, "values": {"overallStressLevel": 31}}]
    return None


class Shape(unittest.TestCase):
    def test_fetch_maps_fields(self):
        r = g.fetch(3, getter=fake_getter)
        self.assertEqual(r["errors"], {})
        t = r["days"][TODAY]
        self.assertEqual(t["kcal"], 2650.0)
        self.assertEqual(t["steps"], 12034)
        self.assertEqual(t["rhr"], 47)
        self.assertEqual(t["stress"], 28)
        self.assertEqual(t["bb_max"], 88)          # summary wins over the body battery endpoint
        self.assertEqual(t["bb_now"], 64)
        self.assertEqual(t["resp"], 14.2)
        self.assertEqual(t["sleep_h"], 7.4)
        self.assertEqual(t["deep_h"], 1.5)
        self.assertNotIn("awake_h", t)             # -1 = no data
        self.assertEqual(t["sleep_score"], 84)
        self.assertEqual(t["hrv"], 63)
        self.assertEqual(t["hrv_status"], "BALANCED")
        self.assertEqual(r["days"][YDAY]["stress"], 31)
        self.assertIn("sleepScores.overall.value", r["present"]["sleep"])

    def test_windows_split_long_ranges(self):
        w = list(g.windows(date(2026, 1, 1), date(2026, 3, 1), 28))
        self.assertEqual(w[0], (date(2026, 1, 1), date(2026, 1, 28)))
        self.assertEqual(w[-1][1], date(2026, 3, 1))
        self.assertTrue(all((e - s).days < 28 for s, e in w))

    def test_one_endpoint_failing_keeps_the_rest(self):
        def getter(path, params):
            if "stress" in path:
                raise g.GarminError("HTTP 500 on /stress")
            return fake_getter(path, params)
        r = g.fetch(3, getter=getter)
        self.assertIn("stress", r["errors"])
        self.assertEqual(r["days"][TODAY]["rhr"], 47)


class BuildIntegration(unittest.TestCase):
    def test_build_stores_garmin_encrypted(self):
        os.environ["DASHBOARD_PASSWORD"] = "correct horse battery staple"
        site = Path(tempfile.mkdtemp())
        no_acts = lambda days: {"rows": {}, "ids": {}, "well": {}, "skipped_strava": 0}
        st = build.run(10, site=site, fetch=no_acts, fetch_streams=lambda i: {},
                       fetch_garmin=lambda d: g.fetch(d, getter=fake_getter))
        self.assertTrue(st["sources"]["garmin"]["ok"])
        raw = (site / "data.enc.json").read_text(encoding="utf-8")
        self.assertNotIn("BALANCED", raw)
        env = json.loads(raw)
        data = crypto_box.Box(os.environ["DASHBOARD_PASSWORD"], *crypto_box.salt_of(env)).decrypt(env)
        self.assertEqual(data["garmin"][TODAY]["sleep_score"], 84)


if __name__ == "__main__":
    unittest.main(verbosity=1)
