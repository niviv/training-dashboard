"""Tests for garmin_sync.py and its build integration, on fake responses. Run: python sync/test_garmin.py"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build  # noqa: E402
import crypto_box  # noqa: E402
import garmin_sync as g  # noqa: E402
import readiness  # noqa: E402

TODAY = readiness.local_today().isoformat()
YDAY = (readiness.local_today() - timedelta(days=1)).isoformat()
NOON = int(datetime.now(timezone.utc).replace(hour=9, minute=0, second=0, microsecond=0).timestamp() * 1000)


def fake_getter(path, params):
    if "dailysummaries" in path:
        # shape seen on a live response
        return [{"calendarDate": TODAY, "calories": {"burnedTotal": 2650.0, "burnedActive": 800.0, "burnedResting": 1850.0},
                 "movement": {"steps": {"value": 12034, "goal": 9500, "distanceInMeters": 9340}, "floorsAscended": {"value": 7}},
                 "heartRate": {"restingValue": 47}, "stress": {"avgLevel": 28, "restDurationInMillis": 18000000},
                 "wellnessChronology": {"endTimestampLocal": f"{TODAY}T14:45:00.0"},
                 "bodyBattery": {"maxValue": 88, "minValue": 21, "latestValue": 64}, "respiration": {"avgValue": 14.2}}]
    if "dailySleepSummariesByDate" in path:
        return {"sleepSummaries": [{"calendarDate": TODAY, "sleepTimeSeconds": 26640, "deepSleepSeconds": 5400,
                                    "remSleepSeconds": 6300, "lightSleepSeconds": 14940, "awakeSleepSeconds": -1,
                                    "sleepScores": {"overall": {"value": 84}}}]}
    if "/hrv-service/" in path:
        return {"hrvSummaries": [{"calendarDate": TODAY, "lastNightAvg": 63, "weeklyAvg": 59, "status": "BALANCED"},
                                 {"calendarDate": YDAY, "lastNightAvg": 57, "weeklyAvg": 58, "status": "BALANCED"}]}
    if "bodyBattery" in path:
        return [{"date": TODAY, "highestValue": 90, "lowestValue": 20,
                 "bodyBatteryValuesArray": [[NOON, "MEASURED", 70], [NOON + 600000, "MEASURED", 68], [NOON + 1200000, "MEASURED", 65]]}]
    if "dailyStress" in path:
        if TODAY not in path:
            return None
        return {"bodyBatteryValuesArray": [[NOON + i * 180000, "MEASURED", 70 - i, 2.0] for i in range(14)]}
    if "dailyHeartRate" in path:
        if params["date"] != TODAY:
            return None
        return {"calendarDate": TODAY, "heartRateValues": [[NOON + i * 120000, None if i == 3 else 60 + i] for i in range(15)]}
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
        self.assertEqual((t["step_goal"], t["km"], t["floors"], t["st_rest"]), (9500, 9.34, 7, 300))
        self.assertEqual(t["asof"], f"{TODAY}T14:45")
        self.assertEqual(t["sleep_h"], 7.4)
        self.assertEqual(t["deep_h"], 1.5)
        self.assertNotIn("awake_h", t)             # -1 = no data
        self.assertEqual(t["sleep_score"], 84)
        self.assertEqual(t["hrv"], 63)
        self.assertEqual(t["hrv_status"], "BALANCED")
        self.assertEqual(r["days"][YDAY]["stress"], 31)
        self.assertIn("sleepScores.overall.value", r["present"]["sleep"])

    def test_intraday_curves(self):
        c = g.fetch(3, getter=fake_getter)["intraday"]
        self.assertEqual([v for _, v in c[TODAY]["bb"]], [68, 65, 62, 58])  # the detailed list replaces the sparse one
        self.assertEqual([v for _, v in c[TODAY]["hr"]], [62, 67, 72])     # 10-minute averages, gaps skipped
        self.assertEqual([b[0] - a[0] for a, b in zip(c[TODAY]["hr"], c[TODAY]["hr"][1:])], [10, 10])
        self.assertNotIn(YDAY, c)

    def test_local_times(self):
        self.assertEqual(g.local_minute("2026-12-19 23:40:00.0"), "2026-12-19T23:40")
        self.assertEqual(g.local_minute(1798379000000)[:4], "2026")
        self.assertIsNone(g.local_minute("soon"))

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
