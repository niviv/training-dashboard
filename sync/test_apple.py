"""Tests for apple_ingest.py on mock shortcut payloads. Run: python sync/test_apple.py"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import apple_ingest as ai  # noqa: E402
import build  # noqa: E402
import crypto_box  # noqa: E402

PW = "correct horse battery staple"
TODAY = date.today().isoformat()
YDAY = (date.today() - timedelta(days=1)).isoformat()


class Parse(unittest.TestCase):
    def test_numbers_and_text(self):
        days = ai.parse_payload({"v": 1,
                                 "day": {"date": YDAY, "steps": "12,034", "active_kcal": 640.4, "rhr": "49 BPM",
                                         "hrv_sdnn": 52, "weight": "73,4 ק״ג"},
                                 "night": {"date": TODAY, "sleep_h": "7.25"}})
        self.assertEqual(days[YDAY], {"steps": 12034, "active_kcal": 640, "rhr": 49, "hrv_sdnn": 52, "weight": 73.4})
        self.assertEqual(days[TODAY], {"sleep_h": 7.25})

    def test_sleep_units(self):
        self.assertAlmostEqual(ai.sleep_hours(435), 7.25)       # minutes
        self.assertAlmostEqual(ai.sleep_hours(26100), 7.25)     # seconds
        self.assertAlmostEqual(ai.sleep_hours("7.25"), 7.25)    # hours

    def test_rejects_bad_values(self):
        days = ai.parse_payload({"day": {"date": YDAY, "steps": -5, "rhr": 400, "hrv_sdnn": "abc", "evil": 1}})
        self.assertEqual(days, {})
        self.assertEqual(ai.parse_payload({"day": {"date": "2001-01-01", "steps": 100}}), {})   # far past
        self.assertEqual(ai.parse_payload("garbage"), {})

    def test_missing_or_odd_dates_fall_back(self):
        y = (ai.local_today() - timedelta(days=1)).isoformat()
        t = ai.local_today().isoformat()
        days = ai.parse_payload({"day": {"steps": 5000}, "night": {"date": "not-a-date", "sleep_h": 7}})
        self.assertEqual(days, {y: {"steps": 5000}, t: {"sleep_h": 7.0}})
        d = date.today() - timedelta(days=2)
        for text in (d.strftime("%b %d, %Y"), d.strftime("%d %b %Y"), d.strftime("%d/%m/%Y"), d.isoformat() + "T09:00:00+02:00"):
            self.assertEqual(ai.parse_date(text), d, text)

    def test_shortcut_variants(self):
        y = (ai.local_today() - timedelta(days=1)).isoformat()
        t = ai.local_today().isoformat()
        flat = ai.parse_payload({"Steps": "8,200", "Active Energy": "512 kcal", "Resting Heart Rate": [48, 50], "sleep": 26100})
        self.assertEqual(flat, {y: {"steps": 8200, "active_kcal": 512, "rhr": 49}, t: {"sleep_h": 7.25}})
        nested_text = ai.parse_payload({"day": json.dumps({"date": y, "steps": 9000}), "night": {"שינה": "7.5"}})
        self.assertEqual(nested_text, {y: {"steps": 9000}, t: {"sleep_h": 7.5}})
        listed = ai.parse_payload({"day": {"steps": [3000, 4000, 1000], "weight": [74.0, 73.4]}})
        self.assertEqual(listed, {y: {"steps": 8000, "weight": 73.4}})

    def test_shape_has_no_values(self):
        sh = ai.shape({"v": 1, "day": {"date": "2026-12-18", "steps": "12034", "note": "secret words"}})
        self.assertNotIn("12034", sh)
        self.assertNotIn("secret", sh)
        self.assertIn("readable date", sh)

    def test_samples_of_one_day_are_summed(self):
        y = (ai.local_today() - timedelta(days=1)).isoformat()
        raw = {"day": {"date": y, "steps": "317\n1,204\n88\n", "active_kcal": ""}}
        self.assertEqual(ai.parse_payload(raw), {y: {"steps": 1609}})      # not just the first sample
        sh = ai.shape(raw)
        self.assertIn("number-text(3 lines)", sh)
        self.assertIn("empty-text", sh)
        self.assertNotIn("317", sh)

    def test_several_days(self):
        t = ai.local_today()
        d = [t - timedelta(days=i) for i in (2, 1, 0)]
        dates = "\n".join(x.strftime("%b %d, %Y at 00:00") for x in d)
        got = ai.parse_payload({"v": 2, "day": {
            "date": dates, "steps": "5321\n8,790\n1023",
            "km": "3.9 km\n6.4 km", "km_dates": "\n".join(x.isoformat() for x in d[:2]),
            "flights": "4\n5"}})                                          # 2 values for 3 dates: ambiguous, dropped
        self.assertEqual(got, {d[0].isoformat(): {"steps": 5321, "km": 3.9}, d[1].isoformat(): {"steps": 8790, "km": 6.4},
                               d[2].isoformat(): {"steps": 1023}})

    def test_by_the_hour(self):
        d = ai.local_today() - timedelta(days=1)
        text = d.strftime("%b %d, %Y at ")
        got = ai.parse_hours({"v": 2, "day": {
            "date": "\n".join(text + h for h in ("9:00 AM", "12:00\u202fPM", "12:00 AM", "11:00 PM")), "steps": "1,200\n300\n10\n5",
            "km": "0.8\n0.2\n0.1", "km_dates": "\n".join(f"{d.isoformat()}T{h}:00+02:00" for h in ("09:00", "09:10", "09:10"))}})[d.isoformat()]
        self.assertEqual({h: v for h, v in enumerate(got["steps"]) if v}, {0: 10, 9: 1200, 12: 300, 23: 5})
        self.assertEqual(got["km"], [[540, 0.8], [550, 0.3]])              # by the minute; the same minute twice is summed
        self.assertEqual((ai.parse_date("21 בדצמ׳ 2026 בשעה 15:05"), ai.parse_minute("21 בדצמ׳ 2026 בשעה 15:05")), (date(2026, 12, 21), 905))
        self.assertEqual((ai.parse_minute("21.12.2026, 3:00 אחה״צ"), ai.parse_minute("21.12.2026, 12:00 לפנה״צ")), (900, 0))
        daily = "\n".join((d - timedelta(days=i)).strftime("%b %d, %Y at 12:00 AM") for i in (1, 0))
        self.assertEqual(ai.parse_hours({"day": {"date": daily, "steps": "5000\n6000"}}), {})     # one line per day is not hourly
        self.assertEqual(ai.parse_payload({"day": {"date": text + "9:00 AM\n" + text + "3:00 PM", "steps": "100\n50"}}), {d.isoformat(): {"steps": 150}})

    def test_cut_first_day_does_not_replace(self):
        sent, minutes = {"2026-12-30": {"steps": 900}, "2026-12-31": {"steps": 50}}, {"2026-12-30": {"steps": [[1300, 900]]}, "2026-12-31": {"steps": [[60, 50]]}}
        days, hours = ai.drop_cut_day(sent, minutes, {"2026-12-30": {"steps": 9000}})
        self.assertEqual((list(days), list(hours)), (["2026-12-31"], ["2026-12-31"]))                      # cut: the fuller day stays
        self.assertEqual(ai.drop_cut_day(sent, minutes, {"2026-12-30": {"steps": 400}}), (sent, minutes))    # yesterday was read midday: now complete
        self.assertEqual(ai.drop_cut_day(sent, minutes, {}), (sent, minutes))

    def test_reading_time_and_throttle(self):
        at = lambda s: datetime.fromisoformat(s)
        apple, meta, ok = ai.merge_reading({}, {}, {"2026-12-20": {"steps": 317}}, at("2026-12-20T10:32"))
        self.assertTrue(ok)
        self.assertEqual(meta, {"2026-12-20": "2026-12-20T10:32"})
        _, _, ok = ai.merge_reading(apple, meta, {"2026-12-20": {"steps": 320}}, at("2026-12-20T10:40"))
        self.assertFalse(ok)                                               # too soon, nothing really changed
        apple, meta, ok = ai.merge_reading(apple, meta, {"2026-12-20": {"steps": 317}}, at("2026-12-20T18:00"))
        self.assertTrue(ok)                                                # same count, but now known until 18:00
        apple, meta, ok = ai.merge_reading(apple, meta, {"2026-12-20": {"steps": 2400}, "2026-12-21": {"steps": 50}}, at("2026-12-21T08:00"))
        self.assertEqual((apple["2026-12-20"]["steps"], meta["2026-12-20"]), (2400, "2026-12-21T08:00"))   # closed
        _, meta2, ok = ai.merge_reading(apple, meta, {"2026-12-20": {"steps": 2400}}, at("2026-12-22T08:00"))
        self.assertFalse(ok)
        self.assertEqual(meta2["2026-12-20"], "2026-12-21T08:00")

    def test_store_encrypted_and_merged(self):
        os.environ["DASHBOARD_PASSWORD"] = PW
        site = Path(tempfile.mkdtemp())
        no_acts = lambda days: {"rows": {}, "ids": {}, "well": {"2026-12-01": {"ctl": 1}}, "skipped_strava": 0}
        build.run(10, site=site, fetch=no_acts, fetch_streams=lambda i: {})
        self.assertTrue(ai.store({YDAY: {"steps": 9000}}, site=site))
        self.assertFalse(ai.store({YDAY: {"steps": 9000}}, site=site))   # same data: no rewrite
        self.assertTrue(ai.store({YDAY: {"rhr": 50}}, site=site))
        raw = (site / "data.enc.json").read_text(encoding="utf-8")
        env = json.loads(raw)
        data = crypto_box.Box(PW, *crypto_box.salt_of(env)).decrypt(env)
        self.assertEqual(data["apple"][YDAY], {"steps": 9000, "rhr": 50})
        self.assertGreater(data["apple_meta"][YDAY][:10], YDAY)          # read after the day ended: complete
        self.assertEqual(data["well"]["2026-12-01"]["ctl"], 1)          # other data untouched
        st = build.run(10, site=site, fetch=no_acts, fetch_streams=lambda i: {})
        self.assertTrue(st["sources"]["apple"]["ok"])                    # sync keeps apple data and reports it
        env = json.loads((site / "data.enc.json").read_text(encoding="utf-8"))
        self.assertIn(YDAY, crypto_box.Box(PW, *crypto_box.salt_of(env)).decrypt(env)["apple"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
