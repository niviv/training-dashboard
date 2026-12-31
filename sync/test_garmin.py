"""Tests for garmin_sync.py and its build integration, on fake responses. Run: python sync/test_garmin.py"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
import build  # noqa: E402
import crypto_box  # noqa: E402
import garmin_sync as g  # noqa: E402
import readiness  # noqa: E402
import wear  # noqa: E402

TODAY = readiness.local_today().isoformat()
YDAY = (readiness.local_today() - timedelta(days=1)).isoformat()
# 11:00 on the local day (the UTC date is still yesterday's between local midnight and 02:00)
NOON = int(datetime.fromisoformat(TODAY + "T11:00").replace(tzinfo=ZoneInfo("Asia/Jerusalem")).timestamp() * 1000)


def gmt(minute, day=TODAY):
    """Local wall-clock minute of `day` as the GMT text Garmin sends."""
    t = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo("Asia/Jerusalem")) + timedelta(minutes=minute)
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.0")


# 23:30 -> 07:00: deep 90 min, REM 105 min, awake 5, the rest light (as in the summary below)
NIGHT = {"dailySleepDTO": {"calendarDate": TODAY}, "sleepLevels": [
    {"startGMT": gmt(a), "endGMT": gmt(b), "activityLevel": lv} for a, b, lv in
    [(-30, 20, 1.0), (20, 110, 0.0), (110, 200, 1.0), (200, 260, 2.0), (260, 265, 3.0), (265, 375, 1.0), (375, 420, 2.0)]]}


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
                                    "awakeCount": 2, "sleepScores": {"overall": {"value": 84, "qualifierKey": "GOOD"},
                                                    "deepPercentage": {"value": 20, "optimalStart": 16.0, "optimalEnd": 33.0, "qualifierKey": "EXCELLENT"}}}]}
    if path == g.SLEEP_DAY_PATH:
        return NIGHT if params["date"] == TODAY else None
    if "/hrv-service/" in path:
        return {"hrvSummaries": [{"calendarDate": TODAY, "lastNightAvg": 63, "weeklyAvg": 59, "status": "BALANCED"},
                                 {"calendarDate": YDAY, "lastNightAvg": 57, "weeklyAvg": 58, "status": "BALANCED"}]}
    if "bodyBattery" in path:
        return [{"date": TODAY, "highestValue": 90, "lowestValue": 20,
                 "bodyBatteryValuesArray": [[NOON, "MEASURED", 70], [NOON + 600000, "MEASURED", 68], [NOON + 1200000, "MEASURED", 65]]}]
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
        self.assertEqual([v for _, v in c[TODAY]["bb"]], [70, 68, 65])
        hr = c[TODAY]["hr"]
        self.assertEqual([v for _, v in hr], [60 + i for i in range(15) if i != 3])     # every reading, the gap skipped
        self.assertEqual({b[0] - a[0] for a, b in zip(hr, hr[1:])}, {2, 4})
        self.assertEqual([v for _, v in g.thin(hr, 10)], [62, 67, 72])
        self.assertNotIn(YDAY, c)

    def test_when_the_watch_was_worn(self):
        off = g.fetch(3, getter=fake_getter)["off"]
        self.assertEqual(off, {TODAY: [[0, 660], [688, 885]]})             # heart rate 11:00-11:28, synced at 14:45
        self.assertEqual(wear.gaps(range(0, 1440, 2), 1440), [])
        self.assertEqual(wear.gaps([*range(0, 600, 2), *range(615, 900, 2)], 900), [])             # 15 minutes: still worn
        self.assertEqual(wear.gaps([], 1440), [[0, 1440]])
        self.assertEqual(g.day_end(YDAY, TODAY, f"{YDAY}T12:00"), 1440)
        self.assertIsNone(g.day_end(TODAY, TODAY, None))

    def test_iphone_only_adds_what_the_watch_missed(self):
        phone = {"steps": [[500, 3000], [640, 1000], [650, 500], [900, 2000]], "km": [[640, 0.8], [650, 0.4], [900, 1.5]]}
        day = lambda total, off=((600, 700),), seen=None: wear.mix({YDAY: [list(x) for x in off]}, {YDAY: phone}, None, {YDAY: seen or [[1440, total]]})[YDAY]
        left_home = day(5000)                                              # the watch missed the 1,500 in the hole
        self.assertEqual((left_home["add"], left_home.get("same")), ({"steps": 1500, "km": 1.2}, None))
        in_the_bag = day(6500)                                             # the watch counted them too: its number stays
        self.assertEqual((in_the_bag["add"], in_the_bag["same"]), ({"steps": 0, "km": 0}, 1500))
        self.assertEqual(day(6300)["add"]["steps"], 0)                     # small differences between devices are not "missed"
        self.assertEqual(day(5750)["add"], {"steps": 750, "km": 0.6})      # half of it in the bag
        self.assertEqual(day(5000, off=())["add"]["steps"], 0)             # worn all day: never the phone
        run_without_phone = day(9000, seen=[[600, 3000], [720, 3000], [1440, 9000]])
        self.assertEqual(run_without_phone["add"]["steps"], 1500)          # syncs around the hole show it was missed

    def test_phone_steps_after_the_last_sync_change_nothing(self):
        phone = {YDAY: {"steps": [[640, 1000], [900, 4000]]}}              # synced at 12:00, bag at 10:40, a walk at 15:00
        got = wear.mix({YDAY: [[600, 700]]}, phone, None, {YDAY: [[720, 1000]]})[YDAY]
        self.assertEqual((got["add"]["steps"], got["same"]), (0, 1000))

    def test_running_totals_are_remembered(self):
        seen = wear.note({}, {YDAY: {"steps": 3000, "asof": f"{YDAY}T10:00"}})
        seen = wear.note(seen, {YDAY: {"steps": 3000, "asof": f"{YDAY}T12:00"}})
        seen = wear.note(seen, {YDAY: {"steps": 9000, "asof": f"{TODAY}T00:00"}})
        self.assertEqual(seen, {YDAY: [[600, 3000], [720, 3000], [1440, 9000]]})
        self.assertEqual(wear.note(seen, {YDAY: {"steps": 9000}}), seen)

    def test_hours_and_old_answers(self):
        hours = {"steps": [0] * 10 + [600] + [0] * 13}
        self.assertEqual(wear.mix({YDAY: [[600, 630]]}, {YDAY: hours}, None, {YDAY: [[1440, 0]]})[YDAY]["add"], {"steps": 300})   # half an hour of it
        self.assertNotIn("add", wear.mix({YDAY: [[0, 90]]}, {})[YDAY])
        old = {YDAY: {"off": [[630, 690]], "add": {"steps": 200}}}
        self.assertEqual(wear.mix({YDAY: [[630, 690]]}, {}, old), old)     # cleared minutes keep the result
        self.assertEqual(wear.mix({YDAY: []}, {}, old), {YDAY: {"off": []}})

    def test_late_watch_sync_is_not_counted_twice(self):
        old, before = {"2026-12-20": [[718, 1440]], "2026-12-19": [[0, 60]]}, {"2026-12-20": {"steps": 4000}, "2026-12-19": {"steps": 7000}}
        now = {"2026-12-20": {"steps": 9000}, "2026-12-19": {"steps": 7000}}
        self.assertEqual(wear.refresh(old, {}, before, now), {"2026-12-19": [[0, 60]]})                    # total grew, holes unknown again
        self.assertEqual(wear.refresh(old, {"2026-12-20": []}, before, now)["2026-12-20"], [])

    def test_empty_heart_rate_on_a_worn_day_is_not_a_hole(self):
        off = g.fetch(3, getter=lambda p, q: {} if "dailyHeartRate" in p else fake_getter(p, q))["off"]
        self.assertNotIn(TODAY, off)                                       # 12,034 steps were counted, so it was worn

    def test_night_stages(self):
        r = g.fetch(3, getter=fake_getter)
        self.assertEqual(r["errors"], {})
        sl = r["intraday"][TODAY]["sl"]
        self.assertEqual(sl[0], [-30, 20, "l"])
        self.assertEqual([s for _, _, s in sl], list("ldlralr"))
        self.assertEqual(sl[-1][1], 420)
        t = r["days"][TODAY]
        self.assertEqual((t["awake_n"], t["deep_lo"], t["deep_hi"], t["sq_deep"]), (2, 16.0, 33.0, "EXCELLENT"))

    def test_night_that_contradicts_the_summary_is_dropped(self):
        self.assertEqual(g.night(NIGHT, TODAY, {"deep_s": 3 * 3600}), [])
        self.assertEqual(g.night({"sleepLevels": [{"activityLevel": 9}, "x"]}, TODAY), [])
        self.assertEqual(g.night(None, TODAY), [])

    def test_old_curves_are_thinned_then_dropped(self):
        today = date(2026, 12, 20)
        rows = [[m, 60] for m in range(0, 60, 2)]
        kept = build.keep_curves({d: {"hr": rows, "bb": [[0, 50]]} for d in ("2026-12-20", "2026-12-19", "2026-12-18", "2026-12-14", "2026-12-13")}, today)
        self.assertEqual(sorted(kept), ["2026-12-14", "2026-12-18", "2026-12-19", "2026-12-20"])
        self.assertEqual([len(kept[d]["hr"]) for d in ("2026-12-20", "2026-12-19", "2026-12-18")], [30, 30, 6])
        self.assertEqual(kept["2026-12-18"]["bb"], [[0, 50]])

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
