"""Tests on mock data for rows, merge, encryption and a full build run.

Run:  python sync/test_build.py
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build  # noqa: E402
import crypto_box  # noqa: E402
import intervals_sync as iv  # noqa: E402

PW = "correct horse battery staple"


def act(**kw):
    base = {
        "id": "i1", "start_date_local": "2026-12-15T17:44:39", "type": "Run", "name": "Run Workout",
        "moving_time": 3762, "distance": 11940, "total_elevation_gain": 42, "icu_training_load": 95,
        "average_heartrate": 174, "average_speed": 3.174, "icu_weighted_avg_watts": None,
        "icu_intensity": 88.5, "icu_efficiency_factor": 1.23, "decoupling": 4.56,
        "icu_hr_zone_times": [10, 30, 900, 1700, 1100], "source": "GARMIN_CONNECT", "gap": 3.2258,
    }
    base.update(kw)
    return base


def field(row, name):
    return row.split("|")[iv.FIELDS.index(name)]


class Rows(unittest.TestCase):
    def test_row_fields(self):
        key, row = iv.to_row(act())
        self.assertEqual(key, "2026-12-15 17:44|R")
        self.assertEqual(len(row.split("|")), len(iv.FIELDS))
        self.assertEqual(field(row, "pace"), "5:15")
        self.assertEqual(field(row, "km"), "11.94")
        self.assertEqual(field(row, "if"), "0.89")
        self.assertEqual(field(row, "np"), "")
        self.assertEqual(field(row, "cat"), "int")
        self.assertEqual(field(row, "z12"), "1")
        self.assertEqual(field(row, "gap"), "5:10")

    def test_full_year_in_key(self):
        key, _ = iv.to_row(act(start_date_local="2027-01-02T07:05:00"))
        self.assertTrue(key.startswith("2027-01-02 07:05"))

    def test_same_hour_two_runs_two_keys(self):
        k1, _ = iv.to_row(act(start_date_local="2026-12-15T17:23:20"))
        k2, _ = iv.to_row(act(start_date_local="2026-12-15T17:44:39"))
        self.assertNotEqual(k1, k2)

    def test_pipe_in_name(self):
        _, row = iv.to_row(act(name="A|B"))
        self.assertEqual(len(row.split("|")), len(iv.FIELDS))
        self.assertEqual(field(row, "name"), "A/B")

    def test_ride_and_virtual(self):
        key, row = iv.to_row(act(type="VirtualRide", average_speed=10, icu_weighted_avg_watts=210.4, name="Zwift"))
        self.assertTrue(key.endswith("|B"))
        self.assertEqual(field(row, "virtual"), "1")
        self.assertEqual(field(row, "pace"), "36")
        self.assertEqual(field(row, "np"), "210")

    def test_classify(self):
        self.assertEqual(iv.classify("R", "Morning run", 40, 90, 0.7), "easy")
        self.assertEqual(iv.classify("R", "Morning run", 100, 90, 0.7), "long")
        self.assertEqual(iv.classify("R", "Tel Aviv race", 40, 10, 0.95), "race")
        self.assertEqual(iv.classify("R", "Morning run", 40, 30, 0.9), "tempo")
        self.assertEqual(iv.classify("S", "Pool", 40, 30, 0.9), "")

    def test_wellness(self):
        w = iv.well_compact({"id": "2026-12-15", "ctl": 41.234, "restingHR": 48, "sleepSecs": 26100,
                             "hrv": None, "sportInfo": [{"type": "Run", "eftp": 300.4}]})
        self.assertEqual(w, {"ctl": 41.2, "rhr": 48, "sleep": 7.25, "eftp_R": 300})

    def test_downsample(self):
        streams = [
            {"type": "time", "data": list(range(0, 35))},
            {"type": "heartrate", "data": [100 + i for i in range(35)]},
            {"type": "watts", "data": [None] * 35},
        ]
        d = iv.downsample(streams)
        self.assertEqual(d["t"], [0, 10, 20, 30])
        self.assertEqual(d["hr"], [100, 110, 120, 130])
        self.assertNotIn("w", d)


class Events(unittest.TestCase):
    def test_event_compact(self):
        e = iv.event_compact({"start_date_local": "2026-12-21T07:00:00", "category": "WORKOUT", "name": "Tempo 10k",
                              "type": "Run", "moving_time": 3300, "distance": 10000, "icu_training_load": 72.4,
                              "description": "private notes"})
        self.assertEqual(e, {"start": "2026-12-21 07:00", "cat": "WORKOUT", "name": "Tempo 10k", "sport": "R",
                             "min": 55, "km": 10.0, "load": 72})

    def test_build_stores_events(self):
        os.environ["DASHBOARD_PASSWORD"] = PW
        site = Path(tempfile.mkdtemp())
        no_acts = lambda days: {"rows": {}, "ids": {}, "well": {}, "skipped_strava": 0}
        ev = [{"start": "2026-12-21 07:00", "cat": "WORKOUT", "name": "Tempo", "sport": "R"}]
        build.run(10, site=site, fetch=no_acts, fetch_streams=lambda i: {}, fetch_events=lambda: (ev, []))
        env = json.loads((site / "data.enc.json").read_text(encoding="utf-8"))
        self.assertEqual(crypto_box.Box(PW, *crypto_box.salt_of(env)).decrypt(env)["events"], ev)


class Merge(unittest.TestCase):
    def test_new_wins_empty_keeps(self):
        self.assertEqual(build.merge_row("a|1|x", "a||y"), "a|1|y")

    def test_merge_rows_adds_and_updates(self):
        out = build.merge_rows({"k1": "a|1", "k2": "b|2"}, {"k2": "b|3", "k3": "c|4"})
        self.assertEqual(out, {"k1": "a|1", "k2": "b|3", "k3": "c|4"})

    def test_merge_well(self):
        out = build.merge_well({"d": {"rhr": 50, "hrv": 60}}, {"d": {"rhr": 48}, "e": {"ctl": 1}})
        self.assertEqual(out, {"d": {"rhr": 48, "hrv": 60}, "e": {"ctl": 1}})


class Crypto(unittest.TestCase):
    def test_roundtrip_and_wrong_password(self):
        box = crypto_box.Box(PW, iterations=1000)
        env = box.encrypt({"x": "שלום", "n": [1, 2]})
        self.assertNotIn("שלום", json.dumps(env))
        self.assertEqual(box.decrypt(env), {"x": "שלום", "n": [1, 2]})
        with self.assertRaises(crypto_box.WrongPassword):
            crypto_box.Box("wrong password!!", iterations=1000).decrypt(env)

    def test_same_salt_reused(self):
        box = crypto_box.Box(PW, iterations=1000)
        env = box.encrypt({})
        salt, iters = crypto_box.salt_of(env)
        self.assertEqual(crypto_box.Box(PW, salt, iters).decrypt(env), {})


class FullRun(unittest.TestCase):
    def setUp(self):
        os.environ["DASHBOARD_PASSWORD"] = PW
        self.tmp = Path(tempfile.mkdtemp())
        self.calls = []

    def fake_fetch(self, rows):
        def f(days):
            out = {"rows": {}, "ids": {}, "well": {"2026-12-15": {"rhr": 48}}, "skipped_strava": 0}
            for a in rows:
                k, r = iv.to_row(a)
                out["rows"][k] = r
                out["ids"][k] = a["id"]
            return out
        return f

    def fake_streams(self, aid):
        self.calls.append(aid)
        return {"t": [0, 10], "hr": [100, 110]}

    def test_build_twice(self):
        now = datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc)
        f = self.fake_fetch([act(id="i1"), act(id="i2", start_date_local="2026-12-15T17:23:20", name="Running")])
        st = build.run(10, site=self.tmp, fetch=f, fetch_streams=self.fake_streams, now=now)
        self.assertTrue(st["sources"]["intervals"]["ok"])
        self.assertTrue(st["changed"])
        raw = (self.tmp / "data.enc.json").read_text(encoding="utf-8")
        self.assertNotIn("Run Workout", raw)
        self.assertEqual(sorted(self.calls), ["i1", "i2"])

        env = json.loads(raw)
        data = crypto_box.Box(PW, *crypto_box.salt_of(env)).decrypt(env)
        self.assertEqual(len(data["acts"]), 2)
        self.assertEqual(data["well"]["2026-12-15"]["rhr"], 48)

        # Second run with the same data: nothing rewritten, no new stream calls.
        mtime = (self.tmp / "data.enc.json").stat().st_mtime_ns
        st2 = build.run(10, site=self.tmp, fetch=f, fetch_streams=self.fake_streams, now=now)
        self.assertFalse(st2["changed"])
        self.assertEqual((self.tmp / "data.enc.json").stat().st_mtime_ns, mtime)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(json.loads((self.tmp / "data.enc.json").read_text())["salt"], env["salt"])

    def test_source_failure_keeps_data(self):
        f = self.fake_fetch([act(id="i1")])
        build.run(10, site=self.tmp, fetch=f, fetch_streams=self.fake_streams)

        def broken(days):
            raise iv.IntervalsError("HTTP 500")
        st = build.run(10, site=self.tmp, fetch=broken, fetch_streams=self.fake_streams)
        self.assertFalse(st["sources"]["intervals"]["ok"])
        env = json.loads((self.tmp / "data.enc.json").read_text())
        self.assertEqual(len(crypto_box.Box(PW, *crypto_box.salt_of(env)).decrypt(env)["acts"]), 1)

    def test_wrong_password_stops(self):
        build.run(10, site=self.tmp, fetch=self.fake_fetch([act()]), fetch_streams=self.fake_streams)
        os.environ["DASHBOARD_PASSWORD"] = "a different long password"
        with self.assertRaises(SystemExit):
            build.run(10, site=self.tmp, fetch=self.fake_fetch([act()]), fetch_streams=self.fake_streams)


if __name__ == "__main__":
    unittest.main(verbosity=1)
