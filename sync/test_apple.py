"""Tests for apple_ingest.py on mock shortcut payloads. Run: python sync/test_apple.py"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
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
        self.assertEqual(data["well"]["2026-12-01"]["ctl"], 1)          # other data untouched
        st = build.run(10, site=site, fetch=no_acts, fetch_streams=lambda i: {})
        self.assertTrue(st["sources"]["apple"]["ok"])                    # sync keeps apple data and reports it
        env = json.loads((site / "data.enc.json").read_text(encoding="utf-8"))
        self.assertIn(YDAY, crypto_box.Box(PW, *crypto_box.salt_of(env)).decrypt(env)["apple"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
