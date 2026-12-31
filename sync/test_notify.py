"""Tests for notify.py on mock data. Run: python sync/test_notify.py"""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import intervals_sync as iv  # noqa: E402
import notify  # noqa: E402


def row(start, **kw):
    a = {"start_date_local": start.replace(" ", "T") + ":00", "type": "Run", "name": "Run Workout", "moving_time": 3600,
         "distance": 10000, "icu_training_load": 80, "average_heartrate": 150, "average_speed": 2.78}
    a.update(kw)
    return iv.to_row(a)


def data_with(keys_rows, well=None):
    return {"acts": dict(keys_rows), "well": well or {}}


# 2026-12-19 07:30 in Israel = 05:30 UTC
MORNING = datetime(2026, 12, 19, 5, 30, tzinfo=timezone.utc)
EVENING = datetime(2026, 12, 19, 17, 0, tzinfo=timezone.utc)
WELL = {"2026-12-18": {"hrv": 60, "ctl": 40, "atl": 50}, "2026-12-19": {"sleep": 7.5, "hrv": 66, "rhr": 48, "ctl": 41, "atl": 35}}


class Decide(unittest.TestCase):
    def test_first_run_sends_nothing_and_marks_all(self):
        d = data_with([row("2026-12-19 06:00")], WELL)
        msgs, st = notify.decide(d, {}, MORNING)
        self.assertEqual(msgs, [])
        self.assertTrue(st["init"])
        self.assertEqual(st["morning"], "2026-12-19")
        msgs2, _ = notify.decide(d, st, MORNING)
        self.assertEqual(msgs2, [])

    def test_new_workout_once(self):
        d = data_with([row("2026-12-18 18:00")])
        _, st = notify.decide(d, {}, EVENING)
        d["acts"].update([row("2026-12-19 18:30", name="Tempo run")])
        msgs, st = notify.decide(d, st, EVENING)
        self.assertEqual([k for k, _ in msgs], ["workout"])
        self.assertIn("Tempo run", msgs[0][1]["title"])
        self.assertIn("10.0 ק״מ".replace(".0", ""), msgs[0][1]["body"])
        self.assertIn("#/a/2026-12-19%2018%3A30%7CR", msgs[0][1]["url"])
        msgs, st = notify.decide(d, st, EVENING)
        self.assertEqual(msgs, [])

    def test_old_backfilled_workout_is_silent(self):
        d = data_with([row("2026-12-18 18:00")])
        _, st = notify.decide(d, {}, EVENING)
        d["acts"].update([row("2026-10-01 08:00")])
        msgs, st = notify.decide(d, st, EVENING)
        self.assertEqual(msgs, [])
        self.assertEqual(len(st["acts"]), 2)

    def test_morning_once_inside_window(self):
        d = data_with([], {"2026-12-18": WELL["2026-12-18"]})
        _, st = notify.decide(d, {}, MORNING)           # init, no sleep yet today
        self.assertEqual(st["morning"], "")
        d["well"]["2026-12-19"] = WELL["2026-12-19"]
        msgs, st = notify.decide(d, st, MORNING)
        self.assertEqual([k for k, _ in msgs], ["morning"])
        body = msgs[0][1]["body"]
        self.assertIn("שינה 7:30", body)
        self.assertIn("HRV 66 (ממוצע 60)", body)
        self.assertIn("כושר יומי +6", body)
        msgs, st = notify.decide(d, st, MORNING)
        self.assertEqual(msgs, [])

    def test_morning_from_garmin_with_readiness(self):
        d = {"acts": {}, "well": {}, "garmin": {}}
        _, st = notify.decide(d, {}, MORNING)
        d["garmin"] = {"2026-12-19": {"sleep_h": 7.4, "hrv": 63}}
        d["readiness"] = {"2026-12-19": {"score": 78, "band": "high"}}
        msgs, _ = notify.decide(d, st, MORNING)
        self.assertEqual([k for k, _ in msgs], ["morning"])
        self.assertTrue(msgs[0][1]["body"].startswith("מוכנות 78 (גבוה)"))
        self.assertIn("שינה 7:24", msgs[0][1]["body"])

    def test_alerts_once(self):
        d = {"acts": {}, "well": {}, "garmin": {}}
        _, st = notify.decide(d, {}, MORNING)
        days = ["2026-12-19", "2026-12-18", "2026-12-17"]
        d["readiness"] = {x: {"score": 40, "band": "low", "factors": {"hrv": {"v": 30}, "load": {"v": 20, "acwr": 1.62}}} for x in days}
        d["signs"] = {"nights": 2, "off": {"hrv": [41, 60], "rhr": [58, 52]}}
        status = {"sources": {"garmin": {"ok": False, "error": "HTTP 401 (key refused or expired)"}}}
        msgs, st = notify.decide(d, st, MORNING, status)
        kinds = [k for k, _ in msgs]
        self.assertIn("alert_load", kinds)
        self.assertIn("alert_signs", kinds)
        self.assertIn("alert_key_garmin", kinds)
        msgs, st = notify.decide(d, st, MORNING, status)
        self.assertEqual([k for k, _ in msgs if k.startswith("alert")], [])

    def test_weekly_summary_on_sunday(self):
        sunday = datetime(2026, 12, 20, 6, 0, tzinfo=timezone.utc)  # 08:00 in Israel
        d = data_with([row("2026-12-15 18:00"), row("2026-12-17 07:00"), row("2026-12-09 07:00")])
        _, st = notify.decide(d, {}, sunday)
        msgs, st = notify.decide(d, st, sunday)
        weekly = [m for k, m in msgs if k == "weekly"]
        self.assertEqual(len(weekly), 1)
        self.assertIn("2 אימונים", weekly[0]["body"])
        self.assertIn("20.0 ק״מ (+10.0)", weekly[0]["body"])
        d["garmin"] = {f"2026-12-{i}": {"sleep_h": 7.5 if i >= 13 else 7.0, "rhr": 52, "kcal": 2400 if i >= 13 else 2300} for i in range(10, 20)}
        body = notify.weekly_message(d, sunday.date())["body"]
        self.assertIn("קלוריות ביום 2,400 (+100)", body)
        self.assertIn("שינה 7:30 (+0:30)", body)
        self.assertTrue(body.endswith("דופק במנוחה 52"))                  # no change: no brackets
        msgs, _ = notify.decide(d, st, sunday)
        self.assertEqual([k for k, _ in msgs if k == "weekly"], [])

    def test_no_morning_in_the_evening(self):
        d = data_with([], {})
        _, st = notify.decide(d, {}, EVENING)
        d["well"] = WELL
        msgs, _ = notify.decide(d, st, EVENING)
        self.assertEqual(msgs, [])

    def test_state_holds_no_plain_keys(self):
        d = data_with([row("2026-12-19 06:00")])
        _, st = notify.decide(d, {}, MORNING)
        self.assertNotIn("2026-12-19", "".join(st["acts"]))


if __name__ == "__main__":
    unittest.main(verbosity=1)
